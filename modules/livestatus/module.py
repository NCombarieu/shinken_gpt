#!/usr/bin/python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2012:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel@goebel-consult.de
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

"""
This Class is a plugin for the Shinken Broker. It is in charge
to get broks, recreate real objects and present them through
a livestatus query interface
"""


properties = {
    'daemons': ['broker', 'scheduler'],
    'type': 'livestatus',
    'phases': ['running'],
    'external': True,
    }

# called by the plugin manager to get an instance


def get_instance(plugin):
    logger.info("[Livestatus Broker] Get a Livestatus instance for plugin %s" % plugin.get_name())

    instance = LiveStatus_broker(plugin)
    return instance

#############################################################################

import errno
import ipaddress
import selectors
import socket
import os
import re
import stat
import sys
import time
import traceback
import queue
import threading

#############################################################################

from shinken.basemodule import BaseModule
from shinken.message import Message
from shinken.log import logger
from shinken.modulesmanager import ModulesManager
from shinken.objects.module import Module
from shinken.daemon import Daemon
from shinken.misc.datamanager import datamgr

# Local import
from . import livestatus_query
from .livestatus_obj import LiveStatus
from .livestatus_regenerator import LiveStatusRegenerator
from .livestatus_query_cache import LiveStatusQueryCache
from .livestatus_client_thread import (
    LiveStatusClientThread,
    IDLE_TIMEOUT,
    MAX_REQUEST_SIZE,
    MAX_WAIT_TIME,
)

# actually "sub-"imported by logstore_sqlite or some others
# until they are corrected to import from the good place we need them here:

from .livestatus_stack import LiveStatusStack
from .log_line import (
    Logline,
    LOGCLASS_INVALID
)

#############################################################################


class BuiltinNullLogStore(BaseModule):
    """Last-resort log store which stores nothing and returns no log line.

    Used only when neither the configured log store nor the logstore-null
    module can be loaded, so that Livestatus keeps answering queries.
    """

    def __init__(self):
        modconf = Module({'module_name': 'builtin-null-logstore',
                          'module_type': 'logstore_null'})
        modconf.properties = {'daemons': ['livestatus'], 'type': 'logstore_null',
                              'external': False, 'phases': ['running']}
        BaseModule.__init__(self, modconf)
        self.max_logs_age = 0

    def load(self, app):
        self.app = app

    def open(self):
        pass

    def close(self):
        pass

    def commit(self):
        pass

    def commit_and_rotate_log_db(self):
        pass

    def manage_log_brok(self, b):
        pass

    def add_filter(self, operator, attribute, reference):
        pass

    def add_filter_and(self, andnum):
        pass

    def add_filter_or(self, ornum):
        pass

    def add_filter_not(self):
        pass

    def get_live_data_log(self):
        return []


def get_int_option(modconf, name, default):
    """Read an option of the module which must be a positive integer."""
    value = str(getattr(modconf, name, default)).strip()
    if not value.isdecimal() or int(value) == 0:
        raise ValueError("livestatus: %s must be a positive integer, not %r" % (name, value))
    return int(value)


def get_bool_option(modconf, name, default):
    """Read an option of the module which must be a boolean."""
    value = str(getattr(modconf, name, default)).strip().lower()
    if value in ('1', 'on', 'true', 'yes'):
        return True
    if value in ('0', 'off', 'false', 'no'):
        return False
    raise ValueError("livestatus: %s must be 0 or 1, not %r" % (name, value))


def is_loopback(host):
    """Tell whether only the local machine can reach a listening address."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == 'localhost'


def parse_allowed_hosts(value):
    """Read the ``allowed_hosts`` option: IPv4 or IPv6 addresses and networks,
    separated by commas.

    An invalid item is an error: ignoring it could open the access to
    everybody.
    """
    networks = []
    for item in value.split(','):
        item = item.strip()
        if item:
            try:
                networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                raise ValueError("livestatus: invalid item %r in allowed_hosts: an IP address "
                                 "or a network is expected" % item) from None
    return networks


def full_safe_close(socket):
    try:
        socket.shutdown(2)
    except Exception as err:
        if getattr(err, 'errno', None) != errno.ENOTCONN:  # else the client has already left
            logger.warning('Error on socket shutdown: %s' % err)
    try:
        socket.close()
    except Exception as err:
        logger.warning('Error on socket close: %s' % err)


# Class for the LiveStatus Broker
# Get broks and listen to livestatus query language requests
class LiveStatus_broker(BaseModule, Daemon):

    def __init__(self, modconf):
        BaseModule.__init__(self, modconf)
        # We can be in a scheduler. If so, we keep a link to it to speed up regenerator phase
        self.scheduler = None
        self.plugins = []
        self.host = getattr(modconf, 'host', '127.0.0.1')
        if self.host == '*':
            self.host = '0.0.0.0'
        self.port = getattr(modconf, 'port', None)
        self.socket = getattr(modconf, 'socket', None)
        if self.port == 'none':
            self.port = None
        if self.port:
            self.port = int(self.port)
        if self.socket == 'none':
            self.socket = None
        mode = str(getattr(modconf, 'socket_mode', '0660'))
        if not re.match(r'^0?[0-7]{3}$', mode):
            raise ValueError("livestatus: socket_mode must be an octal mode like 0660, not %r" % mode)
        self.socket_mode = int(mode, 8)
        self.allowed_hosts = parse_allowed_hosts(getattr(modconf, 'allowed_hosts', ''))
        self.allow_commands = get_bool_option(modconf, 'allow_commands', '1')
        self.max_connections = get_int_option(modconf, 'max_connections', 200)
        self.max_request_size = get_int_option(modconf, 'max_request_size', MAX_REQUEST_SIZE)
        self.idle_timeout = get_int_option(modconf, 'idle_timeout', IDLE_TIMEOUT)
        self.max_wait_time = get_int_option(modconf, 'max_wait_time', MAX_WAIT_TIME)
        self.pnp_path = getattr(modconf, 'pnp_path', '')
        self.debug = getattr(modconf, 'debug', None)
        self.use_query_cache = (getattr(modconf, 'query_cache', '0') == '1')
        if getattr(modconf, 'service_authorization', 'loose') == 'strict':
            self.service_authorization_strict = True
        else:
            self.service_authorization_strict = False
        if getattr(modconf, 'group_authorization', 'strict') == 'strict':
            self.group_authorization_strict = True
        else:
            self.group_authorization_strict = False

        #  This is an "artificial" module which is used when an old-style
        #  shinken-specific.cfg without a separate logstore-module is found.
        self.compat_sqlite = {
            'module_name': 'LogStore',
            'module_type': 'logstore_sqlite',
            'use_aggressive_sql': "0",
            'database_file': getattr(modconf, 'database_file', None),
            'archive_path': getattr(modconf, 'archive_path', None),
            'max_logs_age': getattr(modconf, 'max_logs_age', None),
        }
        # We need to have our regenerator now because it will need to load
        # data from scheduler before main() if in scheduler of course
        self.rg = LiveStatusRegenerator(self.service_authorization_strict, self.group_authorization_strict)
        self.rg.require_authuser = str(getattr(modconf, 'require_authuser', '0')).lower() in (
            '1', 'true', 'yes', 'on')
        self.rg.max_regex_length = int(getattr(modconf, 'max_regex_length', 2048))

        self.client_connections = {}  # keys will be socket of client,
        # values are LiveStatusClientThread instances

        self.db = None
        self.listeners = []
        self._bound_socket = None  # path and stat() of our unix socket
        self._stopped = False  # see do_stop()
        self._next_refusal_log = 0  # monotonic time, see _log_refusal()
        self._listening_thread = None  # created by _main_loop()

    @staticmethod
    def _is_logstore(inst):
        """Tell whether a loaded sub-module instance is a log store."""
        mod_type = inst.properties.get('type', '') or ''
        return mod_type.replace('-', '_').startswith('logstore_')

    def _load_logstore_modules(self, modconfs):
        """Load and init the given log store module configurations.

        A dedicated ModulesManager is used so that the other (already loaded)
        sub-modules are left untouched. The resulting instances are appended
        to our own modules manager, so that they receive the log broks.
        """
        manager = ModulesManager('livestatus', self.modules_manager.modules_path, [])
        manager.set_modules(modconfs)
        try:
            manager.load_and_init()
        except Exception as err:
            logger.error("[Livestatus Broker] Cannot load log store module(s) %s: %s",
                         ', '.join(m.get_name() for m in modconfs), err)
            return []
        stores = [inst for inst in manager.instances if self._is_logstore(inst)]
        self.modules_manager.instances.extend(stores)
        return stores

    def add_compatibility_sqlite_module(self):
        """Create a logstore-sqlite sub-module from old-style parameters.

        Very old configurations put ``database_file``/``max_logs_age``
        directly on the livestatus module instead of declaring a separate
        logstore sub-module. Returns the list of loaded log store instances
        (empty when nothing could be loaded).
        """
        params = dict((k, v) for k, v in self.compat_sqlite.items() if v is not None)
        if 'database_file' not in params:
            return []
        return self._load_logstore_modules([Module(params)])

    def setup_logstore(self):
        """Select the log store used to answer ``GET log`` queries.

        Order of preference:

        1. the log store sub-module(s) declared with ``modules`` (the first
           one that could be loaded is used);
        2. a logstore-sqlite built from old-style parameters set on the
           livestatus module itself (``database_file``...);
        3. logstore-null, with a clear error message: Livestatus keeps
           working (hosts, services, commands...) but the ``log`` table is
           empty. This never loops nor crashes the module.
        """
        stores = [inst for inst in self.modules_manager.instances if self._is_logstore(inst)]
        if not stores:
            stores = self.add_compatibility_sqlite_module()
        if not stores:
            wanted = ', '.join(m.module_name for m in (self.modules or [])
                               if getattr(m, 'module_name', ''))
            if wanted:
                logger.error("[Livestatus Broker] None of the configured log store sub-modules "
                             "(%s) could be loaded (module not found in modules_dir, or failed "
                             "to start). Falling back to logstore-null: Livestatus stays "
                             "available but the 'log' table (history, Thruk events and "
                             "availability reports) will be empty.", wanted)
            else:
                logger.warning("[Livestatus Broker] No log store sub-module configured, using "
                               "logstore-null: the 'log' table will be empty.")
            stores = self._load_logstore_modules([Module({'module_name': 'logstore-null',
                                                          'module_type': 'logstore_null'})])
        if not stores:
            logger.error("[Livestatus Broker] logstore-null module not found either; using a "
                         "built-in empty log store.")
            stores = [BuiltinNullLogStore()]
        if len(stores) > 1:
            logger.warning("[Livestatus Broker] Several log stores configured (%s); only %s is "
                           "used to answer queries.",
                           ', '.join(s.get_name() for s in stores), stores[0].get_name())
        self.db = stores[0]
        load = getattr(self.db, 'load', None)
        if callable(load):
            load(self)
        return self.db

    def open_logstore(self):
        """Open the selected log store, falling back to an empty one on error."""
        try:
            self.db.open()
            if hasattr(self.db, 'prepare_log_db_table'):
                self.db.prepare_log_db_table()
                # Immediately archive data. This also splits old-style (storing logs
                # from more than one day) up into many single-day databases
                if getattr(self.db, 'max_logs_age', 0) > 0:
                    self.db.log_db_do_archive()
        except Exception as err:
            logger.error("[Livestatus Broker] Cannot open the log store %s: %s. Falling back to "
                         "an empty log store: the 'log' table will be empty.",
                         self.db.get_name(), err)
            logger.debug("[Livestatus Broker] %s", traceback.format_exc())
            if self.db in self.modules_manager.instances:
                self.modules_manager.instances.remove(self.db)
            self.db = BuiltinNullLogStore()
            self.db.open()
        return self.db

    # Called by Broker so we can do init stuff
    # TODO: add conf param to get pass with init
    # Conf from arbiter!
    def init(self):
        logger.info("[Livestatus Broker] Init of the Livestatus '%s'" % self.name)
        if livestatus_query.regex is None:
            logger.warning(
                "[Livestatus Broker] The Python package 'regex' is missing: a query with a badly "
                "chosen regular expression can block Livestatus for a very long time. To limit "
                "it to 10 seconds: %s -m pip install regex", sys.executable)
        self.prepare_pnp_path()
        self.rg.load_external_queue(self.from_q)

    # This is called only when we are in a scheduler
    # and just before we are started. So we can gain time, and
    # just load all scheduler objects without fear :) (we
    # will be in another process, so we will be able to hack objects
    # if need)
    def hook_pre_scheduler_mod_start(self, sched):
        logger.info("[Livestatus Broker] pre_scheduler_mod_start")
        self.rg.load_from_scheduler(sched)

    # In a scheduler we will have a filter of what we really want as a brok
    def want_brok(self, b):
        return self.rg.want_brok(b)

    def prepare_pnp_path(self):
        if not self.pnp_path:
            self.pnp_path = False
        elif not os.access(self.pnp_path, os.R_OK):
            problem = 'is not readable'
            try:
                os.stat(self.pnp_path)
            except FileNotFoundError:
                problem = 'does not exist'
            except OSError:  # a directory above it is closed
                pass
            logger.warning("[Livestatus Broker] PNP perfdata path %s %s" % (self.pnp_path, problem))
        if self.pnp_path and not self.pnp_path.endswith('/'):
            self.pnp_path += '/'

    def set_debug(self):
        fdtemp = os.open(self.debug, os.O_CREAT | os.O_WRONLY | os.O_APPEND)
        ## We close out and err
        os.close(1)
        os.close(2)
        os.dup2(fdtemp, 1)  # standard output (1)
        os.dup2(fdtemp, 2)  # standard error (2)

    def main(self):
        self.set_proctitle(self.name)

        self.log = logger
        self.log.load_obj(self)
        # Daemon like init
        self.debug_output = []

        self.modules_manager = ModulesManager('livestatus', self.find_modules_path(), [])
        self.modules_manager.set_modules(self.modules)
        # We can now output some previously silenced debug output
        self.do_load_modules()
        for s in self.debug_output:
            logger.debug("[Livestatus Broker] %s" % s)
        del self.debug_output
        self.setup_logstore()
        self.datamgr = datamgr
        datamgr.load(self.rg)
        self.query_cache = LiveStatusQueryCache()
        if not self.use_query_cache:
            self.query_cache.disable()
        self.rg.register_cache(self.query_cache)

        try:
            self.do_main()
        except Exception as exp:
            msg = Message(id=0, type='ICrash', data={
                'name': self.get_name(),
                'exception': exp,
                'trace': traceback.format_exc()
            })
            self.from_q.put(msg)
            # wait 2 sec so we know that the broker got our message, and die
            time.sleep(2)
            raise

    # A plugin send us en external command. We just put it
    # in the good queue
    def push_external_command(self, e):
        logger.info("[Livestatus Broker] Got an external command: %s" % str(e.__dict__))
        self.from_q.put(e)

    # Real main function
    def do_main(self):
        # Maybe we got a debug dump to do
        if self.debug:
            self.set_debug()
        # I register my exit function
        self.set_exit_handler()
        logger.info("[Livestatus Broker] Go run")

        # Open the logging database
        if self.db is None:
            self.setup_logstore()
        self.open_logstore()

        self.load_plugins()
        self.main_thread_run()

    # Here we will load all plugins (pages) under the webui/plugins
    # directory. Each one can have a page, views and htdocs dir that we must
    # route correctly
    def load_plugins(self):
        pass

    def manage_brok(self, brok):
        """We use this method mostly for the unit tests"""
        brok.prepare()
        self.rg.manage_brok(brok)
        for mod in self.modules_manager.get_internal_instances():
            try:
                mod.manage_brok(brok)
            except Exception as exp:
                logger.debug("[Livestatus Broker] %s" % str(exp.__dict__))
                logger.warning("[%s] The mod %s raise an exception: %s, I'm tagging it to restart later" % (self.name, mod.get_name(), str(exp)))
                logger.debug("[%s] Exception type: %s" % (self.name, type(exp)))
                logger.debug("Back trace of this kill: %s" % (traceback.format_exc()))
                self.modules_manager.set_to_restart(mod)

    def do_stop(self):
        # Called at the end of main_thread_run(), then by BaseModule._main()
        if self._stopped:
            return
        self._stopped = True
        self.interrupted = True
        logger.info("[Livestatus Broker] So I quit")
        # The listening thread first: no new client after this
        if self._listening_thread and self._listening_thread.is_alive():
            self._listening_thread.join()
        for listener in self.listeners:
            full_safe_close(listener)
        self.listeners = []
        if self._bound_socket:
            self._remove_unix_socket()
        for client in self.client_connections.values():
            client.request_stop()
        for client in self.client_connections.values():
            client.join()
        self.client_connections.clear()
        try:
            self.db.close()
        except Exception as err:
            logger.warning('Error on db close: %s' % err)

    def create_listeners(self):
        # A dashboard opens a lot of connections together. The ones that are not in this
        # queue wait one second for another try, or are reset.
        backlog = 128
        if self.port:
            family = socket.AF_INET6 if ':' in self.host else socket.AF_INET
            server = socket.socket(family, socket.SOCK_STREAM)
            server.setblocking(0)
            if hasattr(socket, 'SO_REUSEPORT'):
                try:
                    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except socket.error as err:
                    logger.warning("Can't set SO_REUSEPORT on socket: %s, "
                                   "is it an old kernel ?", err)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((self.host, self.port))
            server.listen(backlog)
            self.listeners.append(server)
            logger.info("[Livestatus Broker] listening on tcp port: %d" % self.port)
            if self.allow_commands and not self.allowed_hosts and not is_loopback(self.host):
                logger.warning(
                    "[Livestatus Broker] Every machine which can reach %s:%d may send external "
                    "commands: Livestatus has no authentication. Listen on 127.0.0.1, set "
                    "allowed_hosts, or set allow_commands to 0.", self.host, self.port)
        if self.socket:
            sock = self._create_unix_socket()
            sock.listen(backlog)
            self.listeners.append(sock)
            logger.info("[Livestatus Broker] listening on unix socket: %s" % str(self.socket))

    def _create_unix_socket(self):
        """Bind the unix socket. Who may write to it may send commands, so it is
        never open to everybody, not even for a short time."""
        path = os.path.abspath(self.socket)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if not stat.S_ISSOCK(os.stat(path).st_mode):
                raise OSError(errno.EEXIST, 'exists and is not a socket: not removed', path)
            os.remove(path)  # left by a previous run
        except FileNotFoundError:
            pass
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.setblocking(0)
        previous_umask = os.umask(0o177)
        try:
            sock.bind(path)
        finally:
            os.umask(previous_umask)
        os.chmod(path, self.socket_mode)
        self._bound_socket = (path, os.stat(path))
        return sock

    def _remove_unix_socket(self):
        """Remove the file of our unix socket, unless another process has
        already bound its own one at the same place."""
        path, status = self._bound_socket
        try:
            if os.path.samestat(os.stat(path), status):
                os.remove(path)
        except OSError as err:
            logger.warning("[Livestatus Broker] Cannot remove the unix socket: %s", err)
        self._bound_socket = None

    def _listening_thread_run(self):
        with selectors.PollSelector() as selector:
            for listener in self.listeners:
                selector.register(listener, selectors.EVENT_READ)
            while not self.interrupted:
                # Whatever happens to one connection, go on with the others
                try:
                    for key, _ in selector.select(1):
                        self._accept_client(key.fileobj)
                    self._forget_finished_clients()
                except Exception:
                    logger.exception("[Livestatus Broker] Error in the listening thread")
                    time.sleep(1)

    def _accept_client(self, listener):
        """Accept one connection and start its thread."""
        try:
            sock, address = listener.accept()
        except (BlockingIOError, ConnectionAbortedError):
            return  # the client has already left
        except OSError as err:
            # Too many open files, for example. The connection stays in the
            # queue of the listener: give the clients some time to leave.
            self._log_refusal("Cannot accept a connection: %s", err)
            time.sleep(0.5)
            return

        if isinstance(address, tuple) and not self._is_allowed(address[0]):
            logger.warning("[Livestatus Broker] Connection attempt from illegal ip address %s",
                           address[0])
            full_safe_close(sock)
            return

        self._forget_finished_clients()
        if len(self.client_connections) >= self.max_connections:
            self._log_refusal("Connection refused: there are already %d connections "
                              "(max_connections)", self.max_connections)
            full_safe_close(sock)
            return

        try:
            new_client = LiveStatusClientThread(sock, address, self)
            new_client.start()
        except Exception as err:  # no thread available, for example
            self._log_refusal("Cannot start the thread of a connection: %s", err)
            sock.close()
            return
        self.client_connections[sock] = new_client
        self.livestatus.count_event('connections')

    def _is_allowed(self, client_ip):
        """Tell whether allowed_hosts accepts this address."""
        if not self.allowed_hosts:
            return True
        address = ipaddress.ip_address(client_ip)
        # IPv4 client of an IPv6 listener (::ffff:192.0.2.1)
        address = getattr(address, 'ipv4_mapped', None) or address
        return any(address in network for network in self.allowed_hosts)

    def _forget_finished_clients(self):
        for sock, client in list(self.client_connections.items()):
            if not client.is_alive():
                del self.client_connections[sock]

    def _log_refusal(self, message, *args):
        """Log an error of the listening thread, once per minute at most: the
        clients try again as fast as they can."""
        now = time.monotonic()
        if now >= self._next_refusal_log:
            self._next_refusal_log = now + 60
            logger.error("[Livestatus Broker] " + message, *args)

    def main_thread_run(self):
        try:
            self._main_loop()
        finally:
            # Also after an error: a remaining thread would keep the process
            # alive, and the broker would not start the module again.
            self.interrupted = True
            self.do_stop()

    # It's the thread function that will get broks
    # and update data. Will lock the whole thing
    # while updating
    def _main_loop(self):
        logger.info("[Livestatus Broker] Livestatus query thread started")
        self.db.open()  # make sure to open the db in this thread..
        # This is the main object of this broker where the action takes place
        self.livestatus = LiveStatus(self.datamgr, self.query_cache, self.db, self.pnp_path, self.from_q)
        self.create_listeners()
        # Not in __init__(), which runs before the fork: up to Python 3.12, a
        # thread object created there always looks dead in the new process.
        self._listening_thread = threading.Thread(target=self._listening_thread_run)
        self._listening_thread.start()

        db_commit_next_time = time.monotonic()

        while not self.interrupted:
            if not self._listening_thread.is_alive() and not self.interrupted:
                # Leave: the broker starts the module again
                raise RuntimeError('the listening thread is dead')
            now = time.monotonic()

            self.livestatus.counters.calc_rate()

            if db_commit_next_time < now:
                db_commit_next_time = now + 3  # only commit every ~3 secs
                self.db.commit_and_rotate_log_db()
                self.modules_manager.try_to_restart_deads()

            try:
                l = self.to_q.get(True, 1)
            except IOError as err:
                if err.errno != errno.EINTR:
                    raise
            except queue.Empty:
                pass
            else:
                for b in l:
                    b.prepare()  # Un-serialize the brok data
                    self.rg.manage_brok(b)
                    for mod in self.modules_manager.get_internal_instances():
                        try:
                            mod.manage_brok(b)
                        except Exception as err:
                            logger.exception(
                                "[%s] Warning: The mod %s raise an exception: %s,"
                                "I'm tagging it to restart later",
                                self.name, mod.get_name(), err)
                            self.modules_manager.set_to_restart(mod)

                # just to have eventually more broks accumulated
                # in our input queue:
                time.sleep(0.1)
