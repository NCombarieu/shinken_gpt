#!/usr/bin/python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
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

import sys
import errno
import os
import re
import time
import socket
import stat
import traceback
import pickle
from shinken.safepickle import SafeUnpickler
import json

import bottle

from shinken.objects.config import Config
from shinken.external_command import ExternalCommandManager
from shinken.dispatcher import Dispatcher
from shinken.http_client import abandon_requests_if
from shinken.misc.sharedsecret import NO_SECRET, SharedSecretError, load_secret
from shinken.daemon import Daemon, Interface
from shinken.http_daemon import InvalidWorkDir
from shinken.log import logger
from shinken.stats import statsmgr
from shinken.brok import Brok
from shinken.external_command import ExternalCommand
from shinken.property import BoolProp
from shinken.misc.common import RateLimiter, limit_queue
from shinken.util import jsonify_r, get_memory, free_memory

# Interface for the other Arbiter
# It connects, and together we decide who's the Master and who's the Slave, etc.
# Here is a also a function to get a new conf from the master
class IForArbiter(Interface):

    doc = 'Does the daemon got a configuration (internal)'
    def have_conf(self, magic_hash):
        # Beware, we got an str in entry, not an int
        magic_hash = int(magic_hash)
        # The master has just sent it, we load it in a moment
        if self.app.new_conf is not None:
            return True
        # I've got a conf and a good one
        if self.app.cur_conf and self.app.cur_conf.magic_hash == magic_hash:
            return True
        else:  # I've no conf or a bad one
            return False
    have_conf.doc = doc


    doc = 'Put a new configuration to the daemon'
    # The master Arbiter is sending us a new conf in a pickle way. Ok, we take it
    def put_conf(self, conf):
        super(IForArbiter, self).put_conf(conf)
        self.app.must_run = False
    put_conf.method = 'POST'
    put_conf.doc = doc


    doc = 'Ask the daemon to do not run'
    # The master arbiter asks me not to run!
    def do_not_run(self):
        # If I'm the master, ignore the command
        if self.app.is_master:
            logger.debug("Received message to not run. "
                         "I am the Master, ignore and continue to run.")
        # Else, I'm just a spare, so I listen to my master
        else:
            logger.debug("Received message to not run. I am the spare, stopping.")
            self.app.last_master_speack = time.monotonic()
            self.app.patience = 1
            self.app.must_run = False
    do_not_run.need_lock = False
    do_not_run.doc = doc


    doc = 'Is it the master arbiter, at work even if its current turn is long'
    # The spare arbiter asks before it takes the lead
    def is_leading(self):
        return self.app.is_leading()
    is_leading.need_lock = False
    is_leading.doc = doc


    doc = 'Get the satellite names sort by type'
    # Here a function called by check_shinken to get daemons list
    def get_satellite_list(self, daemon_type=''):
        res = {}
        for t in ['arbiter', 'scheduler', 'poller', 'reactionner', 'receiver',
                  'broker']:
            if daemon_type and daemon_type != t:
                continue
            satellite_list = []
            res[t] = satellite_list
            daemon_name_attr = t + "_name"
            daemons = self.app.get_daemons(t)
            for dae in daemons:
                if hasattr(dae, daemon_name_attr):
                    satellite_list.append(getattr(dae, daemon_name_attr))
        return res
    get_satellite_list.doc = doc


    doc = 'Dummy call for the arbiter'
    # Dummy call. We are the master, we manage what we want
    def what_i_managed(self):
        return {}
    what_i_managed.need_lock = False
    what_i_managed.doc = doc


    doc = 'Return all the data of the satellites'
    # We will try to export all data from our satellites, but only the json-able fields
    def get_all_states(self):
        res = {}
        for t in ['arbiter', 'scheduler', 'poller', 'reactionner', 'receiver',
                  'broker']:
            lst = []
            res[t] = lst
            for d in getattr(self.app.conf, t + 's'):
                cls = d.__class__
                e = {}
                ds = [cls.properties, cls.running_properties]

                for _d in ds:
                    for prop in _d:
                        if hasattr(d, prop):
                            v = getattr(d, prop)
                            if prop == "realm":
                                if hasattr(v, "realm_name"):
                                    e[prop] = v.realm_name
                            # give a try to a json able object
                            try:
                                json.dumps(v)
                                e[prop] = v
                            except Exception as exp:
                                logger.debug('%s', exp)
                lst.append(e)
        return res
    get_all_states.doc = doc


    # Tables given by get_objects_properties: not the other attributes of the
    # configuration, such as the values of the password macros
    OBJECT_TABLES = ('hosts', 'services', 'contacts', 'commands', 'hostgroups', 'servicegroups')

    # Custom variables that hold a secret, from their name
    SECRET_NAME = re.compile(r'PASS|SECRET|TOKEN|KEY|COMMUNITY', re.IGNORECASE)

    doc = 'Dump all objects of the type in [%s]' % ', '.join(OBJECT_TABLES)
    def get_objects_properties(self, table):
        if table not in self.OBJECT_TABLES:
            raise bottle.HTTPError(403, 'This table is not available')
        res = []
        for obj in getattr(self.app.conf, table, []):
            properties = jsonify_r(obj)
            properties.pop('password', None)
            if properties.get('customs'):
                properties['customs'] = {
                    name: '********' if self.SECRET_NAME.search(name) else value
                    for name, value in properties['customs'].items()}
            res.append(properties)
        return res
    get_objects_properties.doc = doc


# Main Arbiter Class
class Arbiter(Daemon):

    # Broks that wait for a broker. An arbiter raises some for each line of its log and each
    # check of a satellite: this is hours without a broker
    MAX_WAITING_BROKS = 50000

    # External commands that wait for each scheduler, when it is dead for example
    MAX_WAITING_COMMANDS = 10000

    # Seconds given to the brokers at each turn, if they are slow
    MAX_PUSH_TIME = 3

    # A spare arbiter waits more and more if the master leads without speaking to it
    MAX_PATIENCE = 10

    # After this number of seconds in the same turn, the main loop is stuck: a spare arbiter
    # can take the lead. It is also the default limit of shinken-healthcheck
    MAX_TURN_TIME = 180

    # Seconds given to the schedulers to take the last external commands, when we stop
    LAST_COMMANDS_TIME = 5

    # Seconds between two times when we give the state of all the daemons to the broker
    DAEMONS_INTERVAL = 60

    # Seconds before the health check tells that a daemon refuses our shared secret
    MAX_TIME_REFUSED = 300

    def __init__(self, config_files, is_daemon, do_replace, verify_only, debug,
                 debug_file, profile=None, analyse=None, arb_name='',
                 dump_config_file=None, try_start=False):

        super(Arbiter, self).__init__('arbiter', config_files[0], is_daemon, do_replace,
                                      debug, debug_file)

        self.graceful_enabled = False
        # The Arbiter has no properties: this is the value until the configuration is loaded
        self.aggressive_memory_management = False
        self.config_files = config_files
        self.verify_only = verify_only or try_start
        # Verify the configuration, then the start: see check_start()
        self.try_start = try_start
        self.analyse = analyse
        self.arb_name = arb_name
        self.dump_config_file = dump_config_file

        self.broks = []
        self.is_master = False
        self.me = None

        self.nb_broks_send = 0

        # Now tab for external_commands
        self.external_commands = []
        # Maybe a script always sends the same ones to the two arbiters
        self.dropped_commands_warnings = RateLimiter(period=3600)
        self.silent_master_warnings = RateLimiter(period=3600)
        # Rank of the next satellite that is asked for its external commands
        self.next_sat_asked = 0

        self.fifo = None

        # Used to work out if we must still be alive or not
        self.must_run = True
        # A spare arbiter takes the lead after this number of master timeouts
        self.patience = 1
        # When we stop, no request is waited for after this time.monotonic()
        self.end_of_last_requests = 0

        self.interface = IForArbiter(self)
        self.conf = Config()
        self.dispatcher = None



    # For the health check: the daemons that refuse our secret do nothing, although they
    # answer. Anybody can read it, so the names are only in the log. Not at once: it can be a
    # change of the secret, and Podman must see the start of the arbiter
    def secret_problem(self):
        nb_refusals = 0
        if self.must_run and self.dispatcher is not None:
            limit = time.monotonic() - self.MAX_TIME_REFUSED
            for link in self.dispatcher.elements + list(self.dispatcher.arbiters):
                if link.secret_refused_since is not None and link.secret_refused_since < limit:
                    nb_refusals += 1
        if nb_refusals:
            return ('%d daemon(s) refuse its shared secret, its log names them: copy the same '
                    'file to every machine, then restart the daemons' % nb_refusals)
        return super().secret_problem()


    # Use for adding things like broks
    def add(self, b):
        if isinstance(b, Brok):
            self.broks.append(b)
        elif isinstance(b, ExternalCommand):
            self.external_commands.append(b)
        else:
            logger.warning('Cannot manage object type %s (%s)', type(b), b)

    # We must push our broks to the broker
    # because it's stupid to make a crossing connection
    # so we find the broker responsible for our broks,
    # and we send it to him. If it refuses them, they are for the next one, or
    # for the next turn: the main loop has other things to do
    def push_broks_to_broker(self):
        if not any(b.manage_arbiters for b in self.conf.brokers):
            # Nobody will ever take them
            del self.broks[:]
        end = time.monotonic() + self.MAX_PUSH_TIME
        for brk in self.get_working_brokers():
            while self.broks and not self.interrupted and time.monotonic() < end:
                count = len(self.broks)
                if brk.broks_batch > 0:
                    count = min(brk.broks_batch, count)
                if not brk.push_broks(self.broks[:count]):
                    break
                # They are gone, we keep none!
                del self.broks[:count]
                statsmgr.incr('core.arbiter.broks.out', count, 'queue')
        limit_queue(self.broks, self.MAX_WAITING_BROKS, 'broks for the broker')


    # The brokers that can take our broks. Not a spare one that waits: its modules are not
    # loaded
    def get_working_brokers(self):
        return [b for b in self.conf.brokers
                if b.manage_arbiters and b.managed_confs and b.is_available()]


    # Livestatus knows the daemons from their links only. The broker that takes our broks needs
    # all of them if it was restarted, or if it replaces another one. We do not know if one of
    # its modules was restarted alone, so give them again from time to time
    def refresh_daemons_of_broker(self):
        now = time.monotonic()
        for brk in self.get_working_brokers()[:1]:
            if brk.daemons_sent_at is None or now - brk.daemons_sent_at > self.DAEMONS_INTERVAL:
                brk.daemons_sent_at = now
                self.get_initial_broks_from_satellitelinks()


    # We must take external_commands from all satellites
    # like brokers, pollers, reactionners or receivers
    def get_external_commands_from_satellites(self):
        sats = [sat for lst in (self.conf.brokers, self.conf.receivers,
                                self.conf.pollers, self.conf.reactionners) for sat in lst]
        end = time.monotonic() + self.MAX_PUSH_TIME
        for _ in sats:
            if self.interrupted or time.monotonic() > end:
                return
            # Each one in turn, or the last ones would wait forever if the first are slow
            sat = sats[self.next_sat_asked % len(sats)]
            self.next_sat_asked += 1
            # Get only if alive of course
            if sat.is_available():
                self.external_commands.extend(sat.get_external_commands())

    # Our links to satellites can raise broks. We must send them
    def get_broks_from_satellitelinks(self):
        tabs = [self.conf.brokers, self.conf.schedulers,
                self.conf.pollers, self.conf.reactionners,
                self.conf.receivers]
        for tab in tabs:
            for s in tab:
                new_broks = s.get_all_broks()
                _type = s.my_type
                statsmgr.incr('core.arbiter.broks.in.%s' % _type,
                              len(new_broks), 'queue')
                for b in new_broks:
                    self.add(b)

    # Our links to satellites can raise broks. We must send them
    def get_initial_broks_from_satellitelinks(self):
        tabs = [self.conf.brokers, self.conf.schedulers,
                self.conf.pollers, self.conf.reactionners,
                self.conf.receivers]
        # Some daemons may no longer be in the configuration
        self.add(Brok('daemon_names', {tab.inner_class.my_type + 's': [s.get_name() for s in tab]
                                       for tab in tabs}))
        for tab in tabs:
            for s in tab:
                b = s.get_initial_status_brok()
                self.add(b)


    # Load the external commander
    def load_external_command(self, e):
        self.external_command = e
        self.fifo = e.open()


    def get_daemon_links(self, daemon_type):
        # the attribute name to get these differs for schedulers and arbiters
        return daemon_type + 's'


    def load_config_file(self):
        logger.info("Loading configuration")
        # REF: doc/shinken-conf-dispatching.png (1)
        buf = self.conf.read_config(self.config_files)
        raw_objects = self.conf.read_config_buf(buf)

        logger.debug("Opening local log file")

        # First we need to get arbiters and modules
        # so we can ask them for objects
        self.conf.create_objects_for_type(raw_objects, 'arbiter')
        self.conf.create_objects_for_type(raw_objects, 'module')

        self.conf.early_arbiter_linking()

        # Search which Arbiterlink I am
        for arb in self.conf.arbiters:
            if arb.is_me(self.arb_name):
                arb.need_conf = False
                self.me = arb
                self.is_master = not self.me.spare
                if self.is_master:
                    logger.info("I am the master Arbiter: %s", arb.get_name())
                else:
                    logger.info("I am a spare Arbiter: %s", arb.get_name())
                # export this data to our statsmgr object :)
                statsd_host = getattr(self.conf, 'statsd_host', 'localhost')
                statsd_port = getattr(self.conf, 'statsd_port', 8125)
                statsd_interval = getattr(self.conf, 'statsd_interval', 5)
                statsd_prefix = getattr(self.conf, 'statsd_prefix', 'shinken')
                statsd_enabled = getattr(self.conf, 'statsd_enabled', False)
                statsd_types = getattr(self.conf, 'statsd_types', None)
                statsd_pattern = getattr(self.conf, 'statsd_pattern', '')
                statsmgr.register(self, arb.get_name(), 'arbiter',
                                  statsd_host=statsd_host, statsd_port=statsd_port,
                                  statsd_prefix=statsd_prefix,
                                  statsd_enabled=statsd_enabled,
                                  statsd_interval=statsd_interval,
                                  statsd_types=statsd_types,
                                  statsd_pattern=statsd_pattern)

                # Set myself as alive ;)
                self.me.alive = True
            else:  # not me
                arb.need_conf = True

        if not self.me:
            sys.exit("Error: I cannot find my own Arbiter object, I bail out. \
                     To solve it, please change the host_name parameter in \
                     the object Arbiter in the file shinken-specific.cfg. \
                     With the value %s \
                     Thanks." % socket.gethostname())

        logger.info("My own modules: " + ','.join([m.get_name() for m in self.me.modules]))

        self.modules_dir = getattr(self.conf, 'modules_dir', '')

        # Ok it's time to load the module manager now!
        self.load_modules_manager()
        # we request the instances without them being *started*
        # (for those that are concerned ("external" modules):
        # we will *start* these instances after we have been daemonized (if requested)
        self.modules_manager.set_modules(self.me.modules)
        self.do_load_modules()

        # Call modules that manage this read configuration pass
        self.hook_point('read_configuration')

        # Call modules get_objects() to load new objects from them
        # (example modules: glpi, mongodb, dummy_arbiter)
        self.load_modules_configuration_objects(raw_objects)

        # Resume standard operations ###
        self.conf.create_objects(raw_objects)

        # Maybe conf is already invalid
        if not self.conf.conf_is_correct:
            sys.exit("***> One or more problems was encountered "
                     "while processing the config files...")

        # Manage all post-conf modules
        self.hook_point('early_configuration')

        # Load all file triggers
        self.conf.load_triggers()

        # Create Template links
        self.conf.linkify_templates()

        # All inheritances
        self.conf.apply_inheritance()

        # Explode between types
        self.conf.explode()

        # Implicit inheritance for services
        self.conf.apply_implicit_inheritance()

        # Fill default values
        self.conf.fill_default()

        # Remove templates from config
        self.conf.remove_templates()

        # Overrides sepecific service instaces properties
        self.conf.override_properties()

        # Linkify objects to each other
        self.conf.linkify()

        # applying dependencies
        self.conf.apply_dependencies()

        # sets objects initial state
        self.conf.set_initial_state()

        # Hacking some global parameters inherited from Nagios to create
        # on the fly some Broker modules like for status.dat parameters
        # or nagios.log one if there are none already available
        self.conf.hack_old_nagios_parameters()

        # Raise warning about currently unmanaged parameters
        if self.verify_only:
            self.conf.warn_about_unmanaged_parameters()
            self.conf.warn_about_unmanaged_directives()

        # Explode global conf parameters into Classes
        self.conf.explode_global_conf()

        # set our own timezone and propagate it to other satellites
        self.conf.propagate_timezone_option()

        # Look for business rules, and create the dep tree
        self.conf.create_business_rules()
        # And link them
        self.conf.create_business_rules_dependencies()

        # Warn about useless parameters in Shinken
        if self.verify_only:
            self.conf.notice_about_useless_parameters()

        # Manage all post-conf modules
        self.hook_point('late_configuration')

        # Correct conf?
        self.conf.is_correct()

        # Maybe some elements where not wrong, so we must clean if possible
        self.conf.clean()

        # Even if the conf is not correct: the errors about the realms are found here
        # REF: doc/shinken-conf-dispatching.png (2)
        logger.info("Cutting the hosts and services into parts")
        self.confs = self.conf.cut_into_parts()

        # The conf can be incorrect here if the cut into parts see errors like
        # a realm with hosts and not schedulers for it
        if not self.conf.conf_is_correct:
            self.conf.show_errors()
            err = "Configuration is incorrect, sorry, I bail out"
            logger.error(err)
            sys.exit(err)

        logger.info('Things look okay - No serious problems were detected '
                    'during the pre-flight check')

        # Clean objects of temporary/unnecessary attributes for live work:
        self.conf.clean()

        # Ok, here we must check if we go on or not.
        # TODO: check OK or not
        self.log_level = self.conf.log_level
        self.log_backup_count = self.conf.log_backup_count
        self.use_local_log = self.conf.use_local_log
        self.local_log = self.conf.local_log
        self.pidfile = os.path.abspath(self.conf.lock_file)
        self.idontcareaboutsecurity = self.conf.idontcareaboutsecurity
        self.user = self.conf.shinken_user
        self.group = self.conf.shinken_group
        self.daemon_enabled = self.conf.daemon_enabled
        self.daemon_thread_pool_size = self.conf.daemon_thread_pool_size
        self.http_backend = getattr(self.conf, 'http_backend', 'auto')
        self.aggressive_memory_management = self.conf.aggressive_memory_management

        self.accept_passive_unknown_check_results = BoolProp.pythonize(
            getattr(self.me, 'accept_passive_unknown_check_results', '0')
        )

        # If the user sets a workdir, lets use it. If not, use the
        # pidfile directory
        if self.conf.workdir == '':
            self.workdir = os.path.abspath(os.path.dirname(self.pidfile))
        else:
            self.workdir = self.conf.workdir

        #  We need to set self.host & self.port to be used by do_daemon_init_and_start
        self.host = self.me.address
        self.port = self.me.port

        if self.dump_config_file:
            self.dump_config()

        # Exit if we are just here for config checking
        if self.verify_only:
            if self.try_start:
                self.check_start()
            else:
                self.warn_about_shared_secret()
            sys.exit(0)

        if self.analyse:
            self.launch_analyse()
            sys.exit(0)

        # Some properties need to be "flatten" (put in strings)
        # before being send, like realms for hosts for example
        # BEWARE: after the cutting part, because we stringify some properties
        self.conf.prepare_for_sending()

        logger.info("Configuration Loaded")


    def check_start(self):
        """Do what the start does with the configuration, to know if it would fail.

        For shinken-reload: it stops the arbiter only if this one can start again, so it runs
        the check on the same machine with the same account. A problem is logged, with the exit
        code 2, as at the start. The running arbiter keeps its port, its pid file and its log.
        """
        try:
            self.change_to_workdir()
        except InvalidWorkDir as exp:
            logger.error("Cannot use the directory '%s' (workdir): %s", self.workdir, exp)
            sys.exit(2)
        self.change_to_user_group()
        self.setup_pyro_daemon()
        self.check_address()
        if self.use_local_log:
            try:
                # register_local_log() would also write there the messages of this check
                open(self.local_log, 'a', encoding='utf-8').close()
            except OSError as exp:
                logger.error("Opening the log file '%s' failed with '%s'", self.local_log, exp)
                sys.exit(2)


    def check_address(self):
        """Exit if our HTTP server could not listen at the address of our definition."""
        problem = None
        try:
            addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM,
                                           flags=socket.AI_PASSIVE)
        except OSError as exp:
            addresses, problem = [], exp
        for family, kind, proto, _, address in addresses:
            try:
                with socket.socket(family, kind, proto) as sock:
                    sock.bind(address)
                return
            except OSError as exp:
                if exp.errno == errno.EADDRINUSE:
                    # By the running arbiter, that will leave it
                    return
                problem = exp
        logger.error("The arbiter %s cannot listen at its address %s, port %s: %s",
                     self.me.get_name(), self.host, self.port, problem)
        sys.exit(2)


    def warn_about_shared_secret(self):
        """Tell, when the configuration is only checked, that the daemons could
        not talk to each other. It is not an error: the machine or the user that
        checks may have no access to the secret."""
        try:
            problem = '' if load_secret(self.conf.shared_secret_file) else NO_SECRET
        except SharedSecretError as exp:
            problem = str(exp)
        if problem:
            logger.warning('Authentication between daemons: %s', problem)


    def load_modules_configuration_objects(self, raw_objects):
        # Now we ask for configuration modules if they
        # got items for us
        for inst in self.modules_manager.instances:
            # TODO : clean
            if hasattr(inst, 'get_objects'):
                _t = time.time()
                try:
                    r = inst.get_objects()
                except Exception as exp:
                    logger.error("Instance %s raised an exception %s. Log and continue to run",
                                 inst.get_name(), str(exp))
                    logger.error("Back trace of this remove: %s", traceback.format_exc())
                    continue
                statsmgr.timing('hook.get-objects', time.time() - _t, 'perf')
                types_creations = self.conf.types_creations
                for k in types_creations:
                    (cls, clss, prop, dummy) = types_creations[k]
                    if prop in r:
                        for x in r[prop]:
                            # test if raw_objects[k] are already set - if not, add empty array
                            if k not in raw_objects:
                                raw_objects[k] = []
                            # put the imported_from property if the module is not already setting
                            # it so we know where does this object came from
                            if 'imported_from' not in x:
                                x['imported_from'] = 'module:%s' % inst.get_name()
                            # now append the object
                            raw_objects[k].append(x)
                        logger.debug("Added %i objects to %s from module %s",
                                     len(r[prop]), k, inst.get_name())



    def dump_config(self):
        logger.info("Dumping the configuration in %s", self.dump_config_file)
        try:
            # It holds passwords: for us only, even if the file was already there
            fd = os.open(self.dump_config_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(fd, 'w', encoding='utf-8') as dump_file:
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    os.fchmod(fd, 0o600)
                self.conf.dump(dump_file)
        except OSError as exp:
            logger.error("Cannot write the configuration in %s: %s", self.dump_config_file, exp)
            sys.exit(2)


    def launch_analyse(self):

        logger.info("We are doing an statistic analysis on the dump file %s", self.analyse)
        stats = {}
        types = ['hosts', 'services', 'contacts', 'timeperiods', 'commands', 'arbiters',
                 'schedulers', 'pollers', 'reactionners', 'brokers', 'receivers', 'modules',
                 'realms']
        for t in types:
            lst = getattr(self.conf, t)
            nb = len([i for i in lst])
            stats['nb_' + t] = nb
            logger.info("Got %s for %s", nb, t)

        max_srv_by_host = max([len(h.services) for h in self.conf.hosts])
        logger.info("Max srv by host %s", max_srv_by_host)
        stats['max_srv_by_host'] = max_srv_by_host

        f = open(self.analyse, 'w')
        s = json.dumps(stats)
        logger.info("Saving stats data to a file %s", s)
        f.write(s)
        f.close()


    # Main loop function
    def main(self):
        try:
            self.init_log_level('INFO')

            # Log will be broks
            for line in self.get_header():
                logger.info(line)

            self.load_config_file()
            self.init_log_level(self.log_level)

            # Look if we are enabled or not. If ok, start the daemon mode
            self.look_for_early_exit()
            self.do_daemon_init_and_start()

            self.uri_arb = self.http_daemon.register(self.interface)

            # What we send can be sent again by the next arbiter
            abandon_requests_if(self.must_abandon_requests)

            # ok we are now fully daemonized (if requested)
            # now we can start our "external" modules (if any):
            self.modules_manager.start_external_instances()

            # Ok now we can load the retention data
            self.hook_point('load_retention')

            # And go for the main loop
            self.do_mainloop()
        except SystemExit as exp:
            # With a 2.4 interpreter the sys.exit() in load_config_file
            # ends up here and must be handled.
            sys.exit(exp.code)
        except Exception:
            self.print_unrecoverable(traceback.format_exc())
            raise


    def must_abandon_requests(self):
        return self.interrupted and time.monotonic() > self.end_of_last_requests


    def setup_new_conf(self):
        """ Setup a new conf received from a Master arbiter. """
        conf = self.new_conf
        if not conf:
            return
        conf = SafeUnpickler.loads(conf)
        self.new_conf = None
        self.cur_conf = conf
        self.conf = conf
        if self.aggressive_memory_management:
            free_memory()
        # Our address may not be written in the same way in our own configuration files
        me = conf.arbiters.find_by_name(self.me.get_name()) or next(
            (arb for arb in conf.arbiters
             if (arb.address, arb.port) == (self.host, self.port)), None)
        if me is None:
            logger.error("The arbiter %s is not in the configuration of the master arbiter",
                         self.me.get_name())
        else:
            self.me = me
        for arb in conf.arbiters:
            # we now definitively know who we are and who we are not, just keep it.
            arb.is_me = lambda name, is_me=arb is me: is_me


    def do_loop_turn(self):
        # If I am a spare, I wait for the master arbiter to send me
        # true conf.
        if self.me.spare:
            logger.debug("I wait for master")
            self.wait_for_master_death()

        if self.must_run:
            # Main loop
            self.run()


    def get_master_timeout(self):
        master_timeout = 300
        for arb in self.conf.arbiters:
            if not arb.spare:
                master_timeout = arb.check_interval * arb.max_check_attempts
        return master_timeout * self.patience


    # The answer of the master to a spare arbiter, that did not hear it for some time. If we can not
    # reach the schedulers, the spare one, on another machine, maybe can. But a scheduler can also
    # be dead for days, and our turn is only long, or the spare arbiter has just started. So we
    # call it now: whatever we answer, it goes on waiting if it hears us
    def is_leading(self):
        if not self.is_master or self.interrupted or self.main_loop_age() >= self.MAX_TURN_TIME:
            return False
        if self.dispatcher is None or self.dispatcher.can_give_all_confs():
            return True
        for arb in self.dispatcher.arbiters:
            if arb.spare:
                arb.call_at_once()
        return False


    # The master calls do_not_run once per turn of its loop. A turn is long if a daemon is slow
    # to take its configuration, for example. Its HTTP server still answers, so ask it. If two
    # arbiters lead, they take the schedulers from each other
    def is_master_leading(self):
        for arb in self.conf.arbiters:
            if not arb.spare:
                arb.set_arbiter_satellitemap(self.me.satellitemap.get(arb.get_name(), {}))
                if arb.is_leading():
                    return True
        return False


    # We wait (block) for arbiter to send us something
    def wait_for_master_death(self):
        logger.info("Waiting for master death")
        self.last_master_speack = time.monotonic()
        logger.info("I'll wait master for %d seconds", self.get_master_timeout())

        now = heard = self.last_master_speack
        # Seconds since then when we could not hear the master
        absence = 0
        while not self.interrupted:
            last_turn = now
            self.handleRequests(1.0)
            if self.new_conf:
                self.setup_new_conf()

            self.show_waiting()

            now = time.monotonic()
            if self.last_master_speack != heard:
                heard, absence = self.last_master_speack, 0
                self.drop_commands_for_the_master()
            # Our modules go on: maybe the master has just died, and somebody already sends
            # his commands to us
            self.get_objects_from_from_queues()
            limit_queue(self.external_commands, self.MAX_WAITING_COMMANDS,
                        'external commands for the master arbiter')

            # Maybe we were frozen, with our machine for example. The master takes some time
            # before it calls us again
            if now - last_turn > 2:
                absence = min(now - heard, absence + now - last_turn - 1)

            # Now check if master is dead or not. It calls do_not_run while it leads
            if now - heard - absence > self.get_master_timeout():
                if self.is_master_leading():
                    if self.silent_master_warnings.allows('master'):
                        logger.warning("The master arbiter has not called me for %d seconds, but "
                                       "it answers that it leads: I still wait", now - heard)
                    # The answer is worth a call
                    self.interface.do_not_run()
                # It may also have called us while we were asking
                if self.last_master_speack != heard or self.interrupted:
                    continue
                logger.info("Arbiter Master is dead. The arbiter %s take the lead",
                            self.me.get_name())
                for arb in self.conf.arbiters:
                    if not arb.spare:
                        arb.alive = False
                self.must_run = True
                break


    # A command written in the pipe of a waiting spare arbiter. If it waited for the death of
    # the master, it would be run in some days or months
    def drop_commands_for_the_master(self):
        if not self.external_commands:
            return
        if self.dropped_commands_warnings.allows('master'):
            logger.warning("I am the spare arbiter and the master works: I drop the external "
                           "commands that my modules get (%d now), send them to the master",
                           len(self.external_commands))
        self.external_commands = []


    # Take all external commands, make packs and send them to
    # the schedulers
    def push_external_commands_to_schedulers(self):
        # Now get all external commands and put them into the
        # good schedulers
        for ext_cmd in self.external_commands:
            self.external_command.resolve_command(ext_cmd)
        self.external_commands = []

        # Now send them. The ones that a scheduler does not take, or that have no
        # scheduler for now, wait for the next turns
        for sched in self.conf.schedulers:
            sched.push_external_commands()
        if self.interrupted:
            # A second try comes at once
            return
        for holder in list(self.conf.schedulers) + list(self.conf.confs.values()):
            limit_queue(holder.external_commands, self.MAX_WAITING_COMMANDS,
                        'external commands for the schedulers')


    # We stop, for a reload most of the time, or someone else leads now. The commands of the
    # last turn were not sent, as the requests are abandoned when we have to stop
    def send_last_commands(self):
        if self.interrupted:
            # Or they would take other commands after this moment, that nobody would have
            self.terminate_modules()
        self.end_of_last_requests = time.monotonic() + self.LAST_COMMANDS_TIME
        self.get_objects_from_from_queues()
        # With a second try if a scheduler does not answer
        for _ in range(2):
            self.push_external_commands_to_schedulers()
        self.forget_waiting_commands()


    # What we could not send would be run much too late
    def forget_waiting_commands(self):
        nb_lost = nb_unsure = 0
        for holder in list(self.conf.schedulers) + list(self.conf.confs.values()):
            nb_lost += len(holder.external_commands)
            holder.external_commands = []
            if holder.commands_batch is not None:
                nb_unsure += len(holder.commands_batch[1])
                holder.commands_batch = None
        if nb_lost:
            logger.warning('%d external commands are lost: no scheduler took them', nb_lost)
        if nb_unsure:
            logger.warning('%d external commands are maybe lost: the scheduler did not answer '
                           'in time, look at its log before you send them again', nb_unsure)


    # We will log if there are time period activations
    # change as NOTICE in logs.
    def check_and_log_tp_activation_change(self):
        for tp in self.conf.timeperiods:
            tp.check_and_log_activation_change()


    # Main function
    def run(self):
        # Before running, I must be sure who am I
        # The arbiters change, so we must re-discover the new self.me
        for arb in self.conf.arbiters:
            if arb.is_me(self.arb_name):
                self.me = arb

        if self.conf.human_timestamp_log:
            logger.set_human_format()
        logger.info("Begin to dispatch configurations to satellites")
        # A spare which takes the lead too: it can wait for each dead satellite
        self.loading = True
        self.dispatcher = Dispatcher(self.conf, self.me)
        self.dispatcher.check_alive()
        # As in the loop below: the master may have spoken during these checks
        if self.must_run:
            self.dispatcher.check_dispatch()
            # REF: doc/shinken-conf-dispatching.png (3)
            self.dispatcher.dispatch()
            self.dispatcher.push_host_names()

        suppl_socks = None

        # Now create the external commander. It's just here to dispatch
        # the commands to schedulers
        e = ExternalCommandManager(self.conf, 'dispatcher')
        e.load_arbiter(self)
        self.external_command = e

        logger.debug("Run baby, run...")
        timeout = 1.0

        while self.must_run and not self.interrupted:
            elapsed, ins, _ = self.handleRequests(timeout, suppl_socks)

            # If FIFO, read external command
            if ins:
                now = time.monotonic()
                ext_cmds = self.external_command.get()
                if ext_cmds:
                    for ext_cmd in ext_cmds:
                        self.external_commands.append(ext_cmd)
                else:
                    self.fifo = self.external_command.open()
                    if self.fifo is not None:
                        suppl_socks = [self.fifo]
                    else:
                        suppl_socks = None
                elapsed += time.monotonic() - now

            if elapsed or ins:
                timeout -= elapsed
                if timeout > 0:  # only continue if we are not over timeout
                    continue

            # Timeout
            timeout = 1.0  # reset the timeout value

            # Try to see if one of my module is dead, and
            # try to restart previously dead modules :)
            self.check_and_del_zombie_modules()

            # Call modules that manage a starting tick pass
            self.hook_point('tick')

            # Look for logging timeperiods activation change (active/inactive)
            self.check_and_log_tp_activation_change()

            # Now the dispatcher job
            _t = time.time()
            self.dispatcher.check_alive()
            statsmgr.timing('core.arbiter.check-alive', time.time() - _t, 'perf')

            # If some daemons are silent, this took some seconds. The master may have spoken
            # meanwhile, and what we would give now would replace what it gives
            if not self.must_run:
                break

            _t = time.time()
            self.dispatcher.check_dispatch()
            statsmgr.timing('core.arbiter.check-dispatch', time.time() - _t, 'perf')

            # Only the link between the arbiters is cut. If both go on, they take the
            # schedulers from each other, and each time a scheduler loads its configuration
            if self.me.spare and self.dispatcher.another_arbiter_leads:
                self.patience = min(self.patience * 2, self.MAX_PATIENCE)
                logger.warning("I am the spare arbiter: I give the lead to the other one")
                self.must_run = False
                break

            # REF: doc/shinken-conf-dispatching.png (3)
            _t = time.time()
            self.dispatcher.dispatch()
            self.dispatcher.push_host_names()
            statsmgr.timing('core.arbiter.dispatch', time.time() - _t, 'perf')

            _t = time.time()
            self.dispatcher.check_bad_dispatch()
            statsmgr.timing('core.arbiter.check-bad-dispatch', time.time() - _t, 'perf')

            # Now get things from our module instances
            self.get_objects_from_from_queues()

            # Maybe our satellites links raise new broks. Must reap them
            self.get_broks_from_satellitelinks()
            self.refresh_daemons_of_broker()

            # One broker is responsible for our broks,
            # we must give him our broks
            self.push_broks_to_broker()
            self.get_external_commands_from_satellites()
            # self.get_external_commands_from_receivers()
            # send_conf_to_schedulers()

            if self.nb_broks_send != 0:
                logger.debug("Nb Broks send: %d", self.nb_broks_send)
            self.nb_broks_send = 0

            # This request would be abandoned at once: send_last_commands() would wait for its
            # answer, and may have no time left for the commands that it still has to read
            if self.interrupted:
                break

            _t = time.time()
            self.push_external_commands_to_schedulers()
            statsmgr.timing('core.arbiter.push-external-commands', time.time() - _t,
                            'perf')
            self.external_command.check_admin_command()

            # If asked to dump my memory, I will do it
            if self.need_dump_memory:
                self.dump_memory()
                self.need_dump_memory = False

        self.dispatcher.assign_running_confs()
        self.send_last_commands()
        # The command that stops us is about to end: log what it says
        end = time.monotonic() + 1
        while self.external_command.admin_command is not None and time.monotonic() < end:
            time.sleep(0.05)
            self.external_command.check_admin_command()


    def get_daemons(self, daemon_type):
        """ Returns the daemons list defined in our conf for the given type """
        # shouldn't the 'daemon_types' (whatever it is above) be always present?
        return getattr(self.conf, daemon_type + 's', None)


    # Helper functions for retention modules
    # So we give our broks and external commands
    def get_retention_data(self):
        r = {}
        r['broks'] = self.broks
        r['external_commands'] = self.external_commands
        return r


    # Get back our data from a retention module
    def restore_retention_data(self, data):
        broks = data['broks']
        external_commands = data['external_commands']
        self.broks.extend(broks)
        self.external_commands.extend(external_commands)


    # Gets internal metrics for both statsd and
    def get_internal_metrics(self):
        # Queues
        metrics = [
            ('core.arbiter.mem', get_memory(), 'system'),
            ('core.arbiter.external-commands.queue',
             len(self.external_commands), 'queue'),
            ('core.arbiter.broks.queue', len(self.broks), 'queue'),
        ]
        # Objects
        for t in ("contacts", "contactgroups", "hosts", "hostgroups",
                  "services", "servicegroups", "commands"):
            count = len(getattr(self.conf, t))
            metrics.append(('core.arbiter.%s' % t, count, 'object'))
        return metrics


    # Main structure for stats, given over HTTP
    def get_stats_struct(self):
        now = int(time.time())
        # call the daemon one
        res = super(Arbiter, self).get_stats_struct()
        res.update({'name': self.me.get_name(), 'type': 'arbiter'})

        # Managed objects
        res["objects"] = {}
        for t in ("contacts", "contactgroups", "hosts", "hostgroups",
                  "services", "servicegroups", "commands"):
            res["objects"][t] = len(getattr(self.conf, t))

        # Metrics specific
        metrics = res['metrics']
        for metric in self.get_internal_metrics():
            name, value, mtype = metric
            metrics.append((name, value, now, mtype))

        return res
