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

import os
import time
import traceback
import base64
import zlib
import pickle
import uuid

from multiprocessing import active_children


from shinken.satellite import Satellite, describe_conf
from shinken.property import PathProp, IntegerProp
from shinken.log import logger
from shinken.external_command import ExternalCommand, ExternalCommandManager
from shinken.http_client import (HTTPExceptions, HTTPNobodyThere, HTTPNotReady,
                                 HTTPSecretRefused, abandon_requests_if)
from shinken.daemon import Interface
from shinken.misc.common import limit_queue
from shinken.stats import statsmgr
from shinken.util import parse_memory_expr, free_memory

class IStats(Interface):
    """
    Interface for various stats about broker activity
    """

    doc = '''Get raw stats from the daemon:
  * command_buffer_size: external command buffer size
'''
    def get_raw_stats(self):
        app = self.app
        res = {'command_buffer_size': len(app.external_commands)}
        return res
    get_raw_stats.doc = doc

class IBroks(Interface):
    """ Interface for Brokers:
They connect here and get all broks (data for brokers). Data must be ORDERED!
(initial status BEFORE update...) """

    # A broker ask us broks
    def get_broks(self, bname, broks_batch=0):
        res = self.app.get_broks(broks_batch)
        return base64.b64encode(zlib.compress(pickle.dumps(res), 2))
    get_broks.encode = 'raw'

# Our main APP class
class Receiver(Satellite):
    my_type = 'receiver'

    # Seconds before we ask again a scheduler that does not take the commands
    RETRY_DELAY = 5

    # External commands that wait for a scheduler that does not answer, like in the arbiter
    MAX_WAITING_COMMANDS = 10000

    properties = Satellite.properties.copy()
    properties.update({
        'pidfile':   PathProp(default='receiverd.pid'),
        'port':      IntegerProp(default=7773),
        'local_log': PathProp(default='receiverd.log'),
    })

    def __init__(self, config_file, is_daemon, do_replace, debug, debug_file, profile=''):

        super(Receiver, self).__init__(
            'receiver', config_file, is_daemon, do_replace, debug, debug_file)

        # Our arbiters
        self.arbiters = {}

        # Our pollers and reactionners
        self.pollers = {}
        self.reactionners = {}

        # Modules are load one time
        self.have_modules = False

        # Can have a queue of external_commands give by modules
        # will be taken by arbiter to process
        self.external_commands = []
        # and the unprocessed one, a buffer
        self.unprocessed_external_commands = []
        # With direct_routing, by scheduler id and flavor: the ones that we did not send yet, and
        # the batch (its name, its commands) whose answer did not come. Not in self.schedulers,
        # which forgets everything when another scheduler takes a configuration
        self.waiting_commands = {}
        self.commands_batches = {}

        # Host name -> id of its scheduler, and for each id the flavor of the configuration that
        # these names describe. After a reload, the same id can hold other hosts
        self.host_assoc = {}
        self.known_flavors = {}
        self.direct_routing = False
        self.accept_passive_unknown_check_results = False

        self.istats = IStats(self)
        self.ibroks = IBroks(self)

        # Now create the external commander. It's just here to dispatch
        # the commands to schedulers
        e = ExternalCommandManager(None, 'receiver')
        e.load_receiver(self)
        self.external_command = e

    # Schedulers have some queues. We can simplify call by adding
    # elements into the proper queue just by looking at their type
    # Brok -> self.broks
    # TODO: better tag ID?
    # External commands -> self.external_commands
    def add(self, elt):
        cls_type = elt.__class__.my_type
        if cls_type == 'brok':
            # For brok, we TAG brok with our instance_id
            elt.instance_id = 0
            self.broks.append(elt)
            return
        elif cls_type == 'externalcommand':
            logger.debug("Enqueuing an external command: %s", str(ExternalCommand.__dict__))
            self.unprocessed_external_commands.append(elt)


    def push_host_names(self, sched_id, hnames):
        # Without its hosts of the previous configuration
        host_assoc = {h: i for h, i in self.host_assoc.items() if i != sched_id}
        host_assoc.update((h, sched_id) for h in hnames)
        self.host_assoc = host_assoc
        # Maybe the main loop did not load their configuration yet
        self.known_flavors[sched_id] = self.what_i_managed().get(sched_id)


    # The arbiter gives the names just after the configuration, but the modules do not wait for
    # them. Until then, the ones that we have are of the previous configuration, or missing
    def knows_hosts_of(self, sched_id):
        return self.known_flavors.get(sched_id) == self.schedulers[sched_id]['push_flavor']


    # The arbiter took away the schedulers that are dead, but not their hosts
    def is_unknown_host(self, hname):
        return hname not in self.host_assoc and all(map(self.knows_hosts_of, self.schedulers))


    # None if we do not know: the arbiter does
    def get_sched_from_hname(self, hname):
        i = self.host_assoc.get(hname, None)
        if i not in self.schedulers or not self.knows_hosts_of(i):
            return None
        return self.schedulers[i]


    # Get a brok. Our role is to put it in the modules
    # THEY MUST DO NOT CHANGE data of b!!!
    # REF: doc/receiver-modules.png (4-5)
    def manage_brok(self, b):
        to_del = []
        # Call all modules if they catch the call
        for mod in self.modules_manager.get_internal_instances():
            try:
                mod.manage_brok(b)
            except Exception as exp:
                logger.warning("The mod %s raise an exception: %s, I kill it",
                               mod.get_name(), str(exp))
                logger.warning("Exception type: %s", type(exp))
                logger.warning("Back trace of this kill: %s", traceback.format_exc())
                to_del.append(mod)
        # Now remove mod that raise an exception
        self.modules_manager.clear_instances(to_del)


    # We have no worker, so no result
    def give_last_results(self):
        pass


    def do_stop(self):
        self.give_last_commands()
        act = active_children()
        for a in act:
            a.terminate()
            a.join(1)
        super(Receiver, self).do_stop()


    def setup_new_conf(self):
        conf = self.new_conf
        self.cur_conf = conf
        # Got our name from the globals
        if 'receiver_name' in conf['global']:
            name = conf['global']['receiver_name']
        else:
            name = 'Unnamed receiver'
        self.name = name
        self.statsd_host = conf['global']['statsd_host']
        self.statsd_port = conf['global']['statsd_port']
        self.statsd_prefix = conf['global']['statsd_prefix']
        self.statsd_enabled = conf['global']['statsd_enabled']
        self.statsd_interval = conf['global']['statsd_interval']
        self.statsd_types = conf['global']['statsd_types']
        self.statsd_pattern = conf['global']['statsd_pattern']
        self.harakiri_threshold = parse_memory_expr(
            conf['global']['harakiri_threshold'])

        if self.harakiri_threshold is not None:
            self.raw_conf = self.new_conf
        else:
            self.raw_conf = None
        self.new_conf = None
        if self.aggressive_memory_management:
            free_memory()

        statsmgr.register(self, self.name, 'receiver',
                          statsd_host=self.statsd_host,
                          statsd_port=self.statsd_port,
                          statsd_prefix=self.statsd_prefix,
                          statsd_enabled=self.statsd_enabled,
                          statsd_interval=self.statsd_interval,
                          statsd_types=self.statsd_types,
                          statsd_pattern=self.statsd_pattern)
        logger.load_obj(self, name)
        self.direct_routing = conf['global']['direct_routing']
        self.accept_passive_unknown_check_results = \
            conf['global']['accept_passive_unknown_check_results']

        g_conf = conf['global']

        # If we've got something in the schedulers, we do not want it anymore
        for sched_id in conf['schedulers']:

            already_got = False

            # We can already got this conf id, but with another address
            if sched_id in self.schedulers:
                new_addr = conf['schedulers'][sched_id]['address']
                old_addr = self.schedulers[sched_id]['address']
                new_port = conf['schedulers'][sched_id]['port']
                old_port = self.schedulers[sched_id]['port']
                # Should got all the same to be ok :)
                if new_addr == old_addr and new_port == old_port:
                    already_got = True

            if already_got:
                logger.info("[%s] We already got the conf %d (%s)",
                            self.name, sched_id, conf['schedulers'][sched_id]['name'])
                wait_homerun = self.schedulers[sched_id]['wait_homerun']
                actions = self.schedulers[sched_id]['actions']
                external_commands = self.schedulers[sched_id]['external_commands']
                con = self.schedulers[sched_id]['con']

            s = conf['schedulers'][sched_id]
            self.schedulers[sched_id] = s

            if s['name'] in g_conf['satellitemap']:
                s.update(g_conf['satellitemap'][s['name']])

            proto = 'http'
            if s['use_ssl']:
                proto = 'https'
            uri = '%s://%s:%s/' % (proto, s['address'], s['port'])

            self.schedulers[sched_id]['uri'] = uri
            if already_got:
                self.schedulers[sched_id]['wait_homerun'] = wait_homerun
                self.schedulers[sched_id]['actions'] = actions
                self.schedulers[sched_id]['external_commands'] = external_commands
                self.schedulers[sched_id]['con'] = con
            else:
                self.schedulers[sched_id]['wait_homerun'] = []
                self.schedulers[sched_id]['actions'] = {}
                self.schedulers[sched_id]['external_commands'] = []
                self.schedulers[sched_id]['con'] = None
            self.schedulers[sched_id]['running_id'] = 0
            self.schedulers[sched_id]['active'] = s['active']
            self.schedulers[sched_id]['timeout'] = s['timeout']
            self.schedulers[sched_id]['data_timeout'] = s['data_timeout']

            # Do not connect if we are a passive satellite
            if self.direct_routing and not already_got:
                # And then we connect to it :)
                self.pynag_con_init(sched_id)



        logger.debug("[%s] Sending us a configuration: %s", self.name, describe_conf(conf))

        if not self.have_modules:
            self.modules = mods = conf['global']['modules']
            self.have_modules = True
            logger.info("We received modules %s ", mods)

        # Set our giving timezone from arbiter
        use_timezone = conf['global']['use_timezone']
        if use_timezone != 'NOTSET':
            logger.info("Setting our timezone to %s", use_timezone)
            os.environ['TZ'] = use_timezone
            time.tzset()


    # Take all external commands, make packs and send them to
    # the schedulers
    def push_external_commands_to_schedulers(self):
        commands_to_process = self.unprocessed_external_commands
        self.unprocessed_external_commands = []

        # The arbiter takes self.external_commands without the global lock
        with self.external_commands_lock:
            # If we are not in a direct routing mode, just bailout after
            # faking resolving the commands
            if not self.direct_routing:
                self.external_commands.extend(commands_to_process)
                return

            # Now get all external commands and put them into the
            # good schedulers
            for ext_cmd in commands_to_process:
                self.external_command.resolve_command(ext_cmd)

        for sched_id, sched in list(self.schedulers.items()):
            target = (sched_id, sched['push_flavor'])
            self.waiting_commands.setdefault(target, []).extend(sched['external_commands'])
            sched['external_commands'] = []
        for target in list(self.waiting_commands):
            if self.send_waiting_commands(target):
                # At the stop, the arbiter takes them
                if not self.interrupted:
                    limit_queue(self.waiting_commands[target], self.MAX_WAITING_COMMANDS,
                                'external commands for the schedulers')
            else:
                _, commands = self.commands_batches.pop(target, (None, []))
                commands = commands + self.waiting_commands.pop(target)
                with self.external_commands_lock:
                    self.external_commands.extend(commands)


    # We stop: one more try for each scheduler, even if it did not answer some seconds ago
    def route_last_commands(self):
        for sched in self.schedulers.values():
            sched['commands_retry_at'] = 0
        self.push_external_commands_to_schedulers()
        # The arbiter does the rest. If a scheduler only did not answer in time, it runs them
        # twice: a passive result must not be lost
        with self.external_commands_lock:
            for target in list(self.waiting_commands):
                _, commands = self.commands_batches.pop(target, (None, []))
                self.external_commands.extend(commands + self.waiting_commands.pop(target))


    # Return False if the arbiter must send the commands of this scheduler: it did not get them,
    # or the hosts are given in another way since then. If we only miss its answer, it may
    # have run them: we send the same batch again, that it runs only once
    def send_waiting_commands(self, target):
        sched_id, push_flavor = target
        sched = self.schedulers.get(sched_id)
        if sched is None or sched['push_flavor'] != push_flavor:
            return False
        waiting = self.waiting_commands[target]
        batch = self.commands_batches.get(target)
        if batch is None and not waiting:
            return True
        if time.monotonic() < sched.get('commands_retry_at', 0):
            return batch is not None
        if not sched['con']:
            self.pynag_con_init(sched_id)
        if not sched['con']:
            sched['commands_retry_at'] = time.monotonic() + self.RETRY_DELAY
            return batch is not None

        if batch is None:
            batch = self.commands_batches[target] = (uuid.uuid4().hex, waiting)
            self.waiting_commands[target] = []
        batch_id, commands = batch
        name = sched.get('name', sched_id)
        logger.debug("Sending %d commands to scheduler %s", len(commands), name)
        try:
            # The arbiter gives the new configurations to the schedulers first: the flavor tells
            # for which one we chose this scheduler
            sched['con'].post('run_external_commands', {
                'cmds': [extcmd.cmd_line for extcmd in commands], 'batch_id': batch_id,
                'push_flavor': push_flavor})
        except (HTTPNobodyThere, HTTPNotReady, HTTPSecretRefused) as exp:
            logger.warning("Cannot send %d external commands to the scheduler %s, "
                           "the arbiter will do it: %s", len(commands), name, exp)
            sched['con'] = None
            return False
        except HTTPExceptions as exp:
            logger.warning("The scheduler %s did not answer when it got %d external commands, "
                           "I will ask it again: %s", name, len(commands), exp)
            sched['commands_retry_at'] = time.monotonic() + self.RETRY_DELAY
            return True
        except Exception as exp:
            logger.error("A satellite raised an unknown exception: %s (%s)", exp, type(exp))
            return False
        del self.commands_batches[target]
        # The commands that waited behind this batch
        return self.send_waiting_commands(target)


    def do_loop_turn(self):
        self.show_waiting()

        # Begin to clean modules
        self.check_and_del_zombie_modules()

        # Now we check if arbiter speak to us in the pyro_daemon.
        # If so, we listen for it
        # When it push us conf, we reinit connections
        self.watch_for_new_conf(0.0)
        if self.new_conf:
            if self.graceful_enabled and self.switch_process() is True:
                # Child successfully spawned, we're exiting
                return
            self.setup_new_conf()

        # Maybe external modules raised 'objects'
        # we should get them
        self.get_objects_from_from_queues()

        self.push_external_commands_to_schedulers()

        # print "watch new conf 1: begin", len(self.broks)
        self.watch_for_new_conf(1.0)
        # print "get enw broks watch new conf 1: end", len(self.broks)

        # Checks if memory consumption did not exceed allowed thresold
        self.check_memory_usage()


    #  Main function, will loop forever
    def main(self):
        try:
            self.load_config_file()

            self.init_log_level(self.log_level)

            # Look if we are enabled or not. If ok, start the daemon mode
            self.look_for_early_exit()
            self.load_parent_config()

            for line in self.get_header():
                logger.info(line)

            logger.info("[Receiver] Using working directory: %s", os.path.abspath(self.workdir))

            self.do_daemon_init_and_start()
            abandon_requests_if(self.must_abandon_requests)

            self.load_modules_manager()

            self.uri2 = self.http_daemon.register(self.interface)
            logger.debug("The Arbiter uri it at %s", self.uri2)

            self.uri3 = self.http_daemon.register(self.istats)

            # Register ibroks
            if self.ibroks is not None:
                logger.debug("Deconnecting previous Broks Interface")
                self.http_daemon.unregister(self.ibroks)
            # Create and connect it
            self.http_daemon.register(self.ibroks)

            #  We wait for initial conf
            self.wait_for_initial_conf()
            if not self.new_conf:
                self.request_stop()

            self.setup_new_conf()
            self.modules_manager.set_modules(self.modules)
            self.do_load_modules()
            # and start external modules too
            self.modules_manager.start_external_instances()

            # Do the modules part, we have our modules in self.modules
            # REF: doc/receiver-modules.png (1)

            # Now the main loop
            self.do_mainloop()

        except Exception:
            self.print_unrecoverable(traceback.format_exc())
            raise


    # Main structure for stats, given over HTTP
    def get_stats_struct(self):
        # call the daemon one
        res = super(Receiver, self).get_stats_struct()
        res.update({'name': self.name, 'type': 'receiver',
                    'direct_routing': self.direct_routing})
        return res
