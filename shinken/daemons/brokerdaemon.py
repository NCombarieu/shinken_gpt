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
import sys
import time
import traceback
import threading
import copy
from multiprocessing import active_children
from collections import deque

from shinken.brok import Brok
from shinken.satellite import (
    BaseSatellite, IForArbiter as SatelliteIForArbiter, describe_conf, describe_links, load_objects)
from shinken.property import PathProp, IntegerProp
from shinken.util import sort_by_ids, get_memory, parse_memory_expr, free_memory
from shinken.log import logger
from shinken.stats import statsmgr
from shinken.external_command import ExternalCommand
from shinken.http_client import HTTPClient, HTTPExceptions, abandon_requests_if
from shinken.daemon import Daemon, Interface


class IForArbiter(SatelliteIForArbiter):
    """What the arbiter asks to all the satellites, and to the brokers only"""

    doc = 'Keep the objects of a scheduler that is down, but do not ask it anything (internal)'
    # remove_from_conf is for a configuration that does not exist any more, or that
    # another broker has now: our modules forget its objects. But if no scheduler can
    # run it, nobody else shows them: we do, with their last state, and we do not
    # wait for a dead scheduler at each turn. We will get a new configuration.
    def scheduler_is_down(self, sched_id):
        try:
            link = self.app.schedulers[int(sched_id)]
        except (KeyError, ValueError):
            logger.warning("The arbiter told me that the unknown scheduler %r is down", sched_id)
            return
        logger.warning("The scheduler %s is down and no other one replaces it: the modules keep "
                       "the last state of its objects", link['name'])
        link['active'] = False
        link['con'] = None
        # The arbiter sees with it that we know
        link['push_flavor'] = 0
    scheduler_is_down.doc = doc


class IStats(Interface):
    """
    Interface for various stats about broker activity
    """

    doc = 'Get raw stats from the daemon'


    def get_raw_stats(self):
        app = self.app
        res = []

        insts = [inst for inst in app.modules_manager.instances if inst.is_external]
        for inst in insts:
            try:
                res.append({'module_name': inst.get_name(), 'queue_size': inst.to_q.qsize()})
            except Exception as exp:
                res.append({'module_name': inst.get_name(), 'queue_size': 0})

        return res


    get_raw_stats.doc = doc


# Our main APP class
class Broker(BaseSatellite):
    # Seconds in a turn to ask the pollers, the reactionners and the receivers: the broks of the
    # schedulers wait meanwhile, and Livestatus shows them later
    SATELLITES_TIME = 1
    # Seconds between two connections to a daemon. It doubles, up to the maximum, each time that
    # a poller, a reactionner or a receiver makes us wait for nothing
    RETRY_DELAY = 5
    MAX_RETRY_DELAY = 60

    properties = BaseSatellite.properties.copy()
    properties.update({
        'pidfile':   PathProp(default='brokerd.pid'),
        'port':      IntegerProp(default=7772),
        'local_log': PathProp(default='brokerd.log'),
    })


    def __init__(self, config_file, is_daemon, do_replace, debug, debug_file, profile=''):

        super(Broker, self).__init__('broker', config_file, is_daemon, do_replace, debug,
                                     debug_file)

        # Our arbiters
        self.arbiters = {}

        # Our pollers, reactionners and receivers
        self.pollers = {}
        self.reactionners = {}
        self.receivers = {}

        # Rank of the next poller, reactionner or receiver that is asked for its broks
        self.next_satellite_asked = 0

        # Ids of the schedulers whose objects are in our modules
        self.followed_schedulers = set()

        # Modules are load one time
        self.have_modules = False

        # Can have a queue of external_commands given by modules
        # will be processed by arbiter
        self.external_commands = []

        # All broks to manage
        self.broks = deque()  # broks to manage
        self.external_module_broks = deque()  # broks during this loop to send to external modules
        self.broks_lock = threading.RLock()  # to manage lock when managing broks
        # broks raised this turn and that needs to be put in self.broks
        self.broks_internal_raised = []
        # broks raised by the arbiters, we need a lock so the push can be in parallel
        # to our current activities and won't lock the arbiter
        self.arbiter_broks = []
        self.arbiter_broks_lock = threading.RLock()

        self.timeout = 1.0

        self.interface = IForArbiter(self)
        self.istats = IStats(self)


    # Schedulers have some queues. We can simplify the call by adding
    # elements into the proper queue just by looking at their type
    # Brok -> self.broks
    # TODO: better tag ID?
    # External commands -> self.external_commands
    def add(self, elt):
        cls_type = elt.__class__.my_type
        if cls_type == 'brok':
            # For brok, we TAG brok with our instance_id
            elt.instance_id = 0
            self.broks_internal_raised.append(elt)
            return
        elif cls_type == 'externalcommand':
            logger.debug("Enqueuing an external command '%s'", str(ExternalCommand.__dict__))
            # The arbiter takes them without the global lock
            with self.external_commands_lock:
                self.external_commands.append(elt)
        # Maybe we got a Message from the modules, it's way to ask something
        # like from now a full data from a scheduler for example.
        elif cls_type == 'message':
            # We got a message, great!
            logger.debug(str(elt.__dict__))
            if elt.get_type() == 'NeedData':
                data = elt.get_data()
                # Full instance id means: I got no data for this scheduler
                # so give me all dumbass!
                if 'full_instance_id' in data:
                    c_id = data['full_instance_id']
                    source = elt.source
                    logger.info('The module %s is asking me to get all initial data '
                                'from the scheduler %d',
                                source, c_id)
                    # so we just reset the connection and the running_id,
                    # it will just get all new things
                    try:
                        self.schedulers[c_id]['con'] = None
                        self.schedulers[c_id]['running_id'] = 0
                    except KeyError:  # maybe this instance was not known, forget it
                        logger.warning("the module %s ask me a full_instance_id "
                                       "for an unknown ID (%d)!", source, c_id)
            # Maybe a module tells me that it's dead, I must log it's last words...
            if elt.get_type() == 'ICrash':
                data = elt.get_data()
                logger.error('the module %s just crash! Please look at the traceback:',
                             data['name'])
                logger.error(data['trace'])

                # The module death will be looked for elsewhere and restarted.


    # Called by the arbiter to collect external commands raised by our
    # modules (livestatus COMMAND queries, for example). Poller/Reactionner
    # get this for free from Satellite/BaseSatellite; the broker has its own
    # class hierarchy and never had it, so those commands (force check,
    # acknowledge, downtime...) were accepted by modules but silently went
    # nowhere.
    def get_external_commands(self):
        res = self.external_commands
        self.external_commands = []
        return res


    # Get the good tabs for links by the kind. If unknown, return None
    def get_links_from_type(self, d_type):
        t = {'scheduler':   self.schedulers,
             'arbiter':     self.arbiters,
             'poller':      self.pollers,
             'reactionner': self.reactionners,
             'receiver':    self.receivers
             }
        if d_type in t:
            return t[d_type]
        return None


    # Check if we do not connect to often to this
    def is_connection_try_too_close(self, elt):
        elapsed = time.monotonic() - elt['last_connection']
        return elapsed < elt.get('retry_delay', self.RETRY_DELAY)


    # wrapper function for the real function do_
    # just for timing the connection
    def pynag_con_init(self, id, type='scheduler'):
        _t = time.time()
        r = self.do_pynag_con_init(id, type)
        statsmgr.timing('con-init.%s' % type, time.time() - _t, 'perf')
        return r


    # initialize or re-initialize connection with scheduler or
    # arbiter if type == arbiter
    def do_pynag_con_init(self, id, type='scheduler'):
        # Get the good links tab for looping..
        links = self.get_links_from_type(type)
        if links is None:
            logger.debug('Type unknown for connection! %s', type)
            return

        # default timeout for daemons like pollers/reactionners/...
        timeout = 3
        data_timeout = 120

        if type == 'scheduler':
            # If sched is not active, I do not try to init
            # it is just useless
            is_active = links[id]['active']
            if not is_active:
                return
            # schedulers also got real timeout to respect
            timeout = links[id]['timeout']
            data_timeout = links[id]['data_timeout']

        # If we try to connect too much, we slow down our tests
        if self.is_connection_try_too_close(links[id]):
            return

        # Ok, we can now update it
        links[id]['last_connection'] = time.monotonic()

        # DBG: print "Init connection with", links[id]['uri']
        running_id = links[id]['running_id']
        # DBG: print "Running id before connection", running_id
        uri = links[id]['uri']
        try:
            con = links[id]['con'] = HTTPClient(uri=uri,
                                                strong_ssl=links[id]['hard_ssl_name_check'],
                                                timeout=timeout, data_timeout=data_timeout)
        except HTTPExceptions as exp:
            # But the multiprocessing module is not compatible with it!
            # so we must disable it immediately after
            logger.info("Connection problem to the %s %s: %s", type, links[id]['name'], str(exp))
            links[id]['con'] = None
            return

        try:
            # initial ping must be quick
            con.get('ping')
            new_run_id = con.get('get_running_id')
            new_run_id = float(new_run_id)
            # data transfer can be longer

            # The schedulers have been restarted: it has a new run_id.
            # So we clear all verifs, they are obsolete now.
            if new_run_id != running_id:
                logger.debug("[%s] New running id for the %s %s: %s (was %s)",
                             self.name, type, links[id]['name'], new_run_id, running_id)
                del links[id]['broks'][:]
                # we must ask for a new full broks if
                # it's a scheduler
                if type == 'scheduler':
                    logger.debug("[%s] I ask for a broks generation to the scheduler %s",
                                 self.name, links[id]['name'])
                    con.get('fill_initial_broks', {'bname': self.name}, wait='long')
            # Ok all is done, we can save this new running id
            links[id]['running_id'] = new_run_id
        except HTTPExceptions as exp:
            logger.info("Connection problem to the %s %s: %s", type, links[id]['name'], str(exp))
            links[id]['con'] = None
            return
        except KeyError as exp:
            logger.info("the %s '%s' is not initialized: %s", type, links[id]['name'], str(exp))
            links[id]['con'] = None
            traceback.print_stack()
            return
        except (TypeError, ValueError) as exp:
            logger.warning("The %s %s gave a malformed running id, I drop the connection: %s",
                           type, links[id]['name'], exp)
            links[id]['con'] = None
            return

        logger.info("Connection OK to the %s %s", type, links[id]['name'])


    # Get a brok. Our role is to put it in the modules
    # DO NOT CHANGE data of b!!!
    # REF: doc/broker-modules.png (4-5)
    def manage_brok(self, b):
        # Call all modules if they catch the call
        for mod in self.modules_manager.get_internal_instances():
            try:
                mod.manage_brok(b)
            except Exception as exp:
                logger.debug(str(exp.__dict__))
                logger.warning("The mod %s raise an exception: %s, I'm tagging it to restart later",
                               mod.get_name(), str(exp))
                logger.warning("Exception type: %s", type(exp))
                logger.warning("Back trace of this kill: %s", traceback.format_exc())
                self.modules_manager.set_to_restart(mod)


    # Add broks (a tab) to different queues for
    # internal and external modules
    def add_broks_to_queue(self, broks):
        statsmgr.incr('core.broker.broks.in', len(broks), 'queue')
        # Ok now put in queue broks to be managed by
        # internal modules
        with self.broks_lock:
            self.broks.extend(broks)
            self.external_module_broks.extend(broks)


    # Each turn we get all broks from
    # self.broks_internal_raised and we put them in
    # self.broks
    def interger_internal_broks(self):
        self.add_broks_to_queue(self.broks_internal_raised)
        self.broks_internal_raised = []


    # We will get in the broks list the broks from the arbiters,
    # but as the arbiter_broks list can be push by arbiter without Global lock,
    # we must protect this with he list lock
    def interger_arbiter_broks(self):
        with self.arbiter_broks_lock:
            self.add_broks_to_queue(self.arbiter_broks)
            self.arbiter_broks = []


    # The arbiter can take a scheduler away from us (see remove_from_conf), for
    # example because it was removed from the configuration. Nobody will send
    # broks for its objects any more, so tell the modules to forget them
    def forget_removed_schedulers(self):
        removed = self.followed_schedulers.difference(self.schedulers)
        self.followed_schedulers = set(self.schedulers)
        for sched_id in sorted(removed):
            logger.info("The scheduler %d was removed, the modules must forget it", sched_id)
            self.add_broks_to_queue([Brok('clean_all_my_instance_id',
                                          {'instance_id': sched_id, 'removed': True})])


    # The logs of the pollers, of the reactionners and of the receivers. One that does not answer
    # makes us wait for its timeout: only one of them can do it in a turn, and less and less
    # often. The ones that have no time left are the first ones of the next turn
    def get_new_broks_of_satellites(self):
        kinds = ('poller', 'reactionner', 'receiver')
        satellites = [(kind, link_id) for kind in kinds
                      for link_id in self.get_links_from_type(kind)]
        spent = dict.fromkeys(kinds, 0)
        start = now = time.monotonic()
        for _ in satellites:
            if now - start >= self.SATELLITES_TIME:
                break
            kind, link_id = satellites[self.next_satellite_asked % len(satellites)]
            self.next_satellite_asked += 1
            before = now
            self.get_new_broks_of(kind, link_id)
            now = time.monotonic()
            spent[kind] += now - before
            link = self.get_links_from_type(kind)[link_id]
            if link.get('con') is None and now - before >= self.SATELLITES_TIME:
                link['last_connection'] = now
                link['retry_delay'] = min(2 * link.get('retry_delay', self.RETRY_DELAY),
                                          self.MAX_RETRY_DELAY)
            elif link.get('con') is not None or link['last_connection'] >= before:
                # It answered, or refused the connection at once: it can start at any moment
                link['retry_delay'] = self.RETRY_DELAY
        for kind in kinds:
            statsmgr.timing('core.broker.get-new-broks.%s' % kind, spent[kind], 'perf')


    # We get new broks from schedulers
    # REF: doc/broker-modules.png (2)
    def get_new_broks(self, type='scheduler'):
        # Get the good links tab for looping..
        links = self.get_links_from_type(type)
        if links is None:
            logger.debug('Type unknown for connection! %s', type)
            return

        # We check for new check in each schedulers and put
        # the result in new_checks
        for sched_id in links:
            self.get_new_broks_of(type, sched_id)


    def get_new_broks_of(self, type, sched_id):
        link = self.get_links_from_type(type)[sched_id]
        try:
            con = link['con']
            if con is not None:  # None = not initialized
                t0 = time.time()
                # Before ask a call that can be long, do a simple ping to be sure it is alive
                con.get('ping')
                tmp_broks = con.get(
                    'get_broks',
                    {'bname': self.name, 'broks_batch': self.broks_batch},
                    wait='long')
                try:
                    tmp_broks = load_objects(tmp_broks)
                except ValueError as exp:
                    logger.error('Cannot load broks data from %s : %s',
                                 link['name'], exp)
                    link['con'] = None
                    return
                logger.debug("%s Broks get in %s", len(tmp_broks), time.time() - t0)
                if type == 'scheduler':
                    tmp_broks = self.drop_old_objects(sched_id, tmp_broks)
                else:
                    for b in tmp_broks:
                        b.instance_id = link['instance_id']
                # Ok, we can add theses broks to our queues
                self.add_broks_to_queue(tmp_broks)
            else:  # no con? make the connection
                self.pynag_con_init(sched_id, type=type)
        # Ok, con is not known, so we create it
        except KeyError as exp:
            logger.debug("Key error for get_broks : %s", str(exp))
            self.pynag_con_init(sched_id, type=type)
        except HTTPExceptions as exp:
            logger.warning("Connection problem to the %s %s: %s",
                           type, link['name'], str(exp))
            link['con'] = None
        # scheduler must not #be initialized
        except AttributeError as exp:
            logger.warning("The %s %s should not be initialized: %s",
                           type, link['name'], str(exp))
        # scheduler must not have checks
        #  What the F**k? We do not know what happened,
        # so.. bye bye :)
        except Exception as x:
            logger.error(str(x))
            logger.error(traceback.format_exc())
            sys.exit(1)


    # There is only one instance id for the arbiter, the schedulers, us and our
    # modules: the id of the configuration that a scheduler runs, whatever this
    # scheduler is, a spare for example. The scheduler wrote it in its broks.
    # But it can still run the previous configuration, when the arbiter has just
    # given it another one: the objects of the previous one would replace the ones
    # that another scheduler sends now. It will send its new ones by itself.
    # The logs and the results are always useful.
    def drop_old_objects(self, sched_id, broks):
        uri = self.schedulers[sched_id]['uri']
        # The arbiter may not have taken the previous configuration away from us yet
        conf_ids = [i for i, link in self.schedulers.items() if link['uri'] == uri]
        return [b for b in broks
                if getattr(b, 'instance_id', None) in conf_ids
                or not (b.type.startswith('initial_') or b.type in (
                    'clean_all_my_instance_id', 'program_status', 'update_program_status'))]


    # Helper function for module, will give our broks
    def get_retention_data(self):
        return self.broks


    # Get back our broks from a retention module
    def restore_retention_data(self, data):
        self.broks.extend(data)


    def do_stop(self):
        # The ones of Livestatus
        self.give_last_commands()
        act = active_children()
        for a in act:
            a.terminate()
            a.join(1)
        super(Broker, self).do_stop()


    def setup_new_conf(self):
        conf = self.new_conf
        self.cur_conf = conf
        # Got our name from the globals
        g_conf = conf['global']
        if 'broker_name' in g_conf:
            name = g_conf['broker_name']
        else:
            name = 'Unnamed broker'
        self.name = name
        props_to_get = ['broks_batch',
                        'statsd_host', 'statsd_port', 'statsd_prefix',
                        'statsd_enabled', 'statsd_interval', 'statsd_types',
                        'statsd_pattern']
        for prop in props_to_get:
            v = g_conf[prop]
            setattr(self, prop, v)
        self.harakiri_threshold = parse_memory_expr(g_conf['harakiri_threshold'])

        if self.harakiri_threshold is not None:
            self.raw_conf = self.new_conf
        else:
            self.raw_conf = None
        self.new_conf = None
        if self.aggressive_memory_management:
            free_memory()
        # We got a name so we can update the logger and the stats global objects
        logger.load_obj(self, name)
        statsmgr.register(self, name, 'broker',
                          statsd_host=self.statsd_host,
                          statsd_port=self.statsd_port,
                          statsd_prefix=self.statsd_prefix,
                          statsd_enabled=self.statsd_enabled,
                          statsd_interval=self.statsd_interval,
                          statsd_types=self.statsd_types,
                          statsd_pattern=self.statsd_pattern)

        logger.debug("[%s] Sending us a configuration: %s", self.name, describe_conf(conf))
        # If we've got something in the schedulers, we do not
        # want it anymore
        # self.schedulers.clear()
        for sched_id in conf['schedulers']:
            # Must look if we already have it to do not overdie our broks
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
                broks = self.schedulers[sched_id]['broks']
                running_id = self.schedulers[sched_id]['running_id']
            else:
                broks = []
                running_id = 0
            s = conf['schedulers'][sched_id]
            self.schedulers[sched_id] = s

            # replacing scheduler address and port by those defined in satellitemap
            if s['name'] in g_conf['satellitemap']:
                s = dict(s)  # make a copy
                s.update(g_conf['satellitemap'][s['name']])
            proto = 'http'
            if s['use_ssl']:
                proto = 'https'
            uri = '%s://%s:%s/' % (proto, s['address'], s['port'])
            self.schedulers[sched_id]['uri'] = uri

            self.schedulers[sched_id]['broks'] = broks
            self.schedulers[sched_id]['running_id'] = running_id
            self.schedulers[sched_id]['active'] = s['active']
            self.schedulers[sched_id]['last_connection'] = 0
            self.schedulers[sched_id]['timeout'] = s['timeout']
            self.schedulers[sched_id]['data_timeout'] = s['data_timeout']

        logger.info("We have our schedulers: %s", describe_links(self.schedulers))

        # Now the arbiters. We do not connect to them: connection hangs
        self.setup_links(self.arbiters, conf['arbiters'], g_conf['satellitemap'])
        logger.info("We have our arbiters: %s", describe_links(self.arbiters))

        self.setup_links(self.pollers, conf['pollers'], g_conf['satellitemap'])
        logger.info("We have our pollers: %s", describe_links(self.pollers))

        self.setup_links(self.reactionners, conf['reactionners'], g_conf['satellitemap'])
        logger.info("We have our reactionners: %s", describe_links(self.reactionners))

        self.setup_links(self.receivers, conf['receivers'], g_conf['satellitemap'])
        logger.info("We have our receivers: %s", describe_links(self.receivers))

        if not self.have_modules:
            self.modules = mods = conf['global']['modules']
            self.have_modules = True
            logger.info("We received modules %s ", mods)

            # Ok now start, or restart them!
            # Set modules, init them and start external ones
            self.modules_manager.set_modules(self.modules)
            self.do_load_modules()
            self.modules_manager.start_external_instances()

        # Set our giving timezone from arbiter
        use_timezone = conf['global']['use_timezone']
        if use_timezone != 'NOTSET':
            logger.info("Setting our timezone to %s", use_timezone)
            os.environ['TZ'] = use_timezone
            time.tzset()

        # Connection init with Schedulers
        for sched_id in self.schedulers:
            self.pynag_con_init(sched_id, type='scheduler')

        # The main loop connects to the others: one that does not answer must not delay the
        # objects that the schedulers have for us


    # Take the links to the arbiters, pollers, reactionners or receivers from a
    # new configuration. What we know of a link that we already have is kept:
    # its broks, and the running id that tells if the daemon was restarted
    def setup_links(self, links, new_links, satellitemap):
        for link_id, link in new_links.items():
            known = links.get(link_id, {'broks': [], 'running_id': 0})
            links[link_id] = link

            # replacing the address and port by those defined in satellitemap
            location = dict(link)
            location.update(satellitemap.get(link['name'], {}))
            proto = 'https' if location['use_ssl'] else 'http'
            link['uri'] = '%s://%s:%s/' % (proto, location['address'], location['port'])

            link['broks'] = known['broks']
            link['running_id'] = known['running_id']
            link['instance_id'] = 0  # No use so all to 0
            link['last_connection'] = 0


    # An arbiter ask us to wait for a new conf, so we must clean
    # all our mess we did, and close modules too
    def clean_previous_run(self):
        # Clean all lists
        self.schedulers.clear()
        self.pollers.clear()
        self.reactionners.clear()
        self.receivers.clear()
        self.followed_schedulers.clear()
        # The broks and external commands already received are kept

        # And now modules
        self.have_modules = False
        self.modules_manager.clear_instances()


    # Gets internal metrics for both statsd and
    def get_internal_metrics(self):
        # Queues
        metrics = [
            ('core.broker.mem', get_memory(), 'system'),
            ('core.broker.external-commands.queue',
             len(self.external_commands), 'queue'),
            ('core.broker.broks.queue', len(self.broks), 'queue'),
        ]
        return metrics


    # Main structure for stats, given over HTTP
    def get_stats_struct(self):
        now = int(time.time())
        # call the daemon one
        res = super(Broker, self).get_stats_struct()
        res.update({'name': self.name, 'type': "broker"})
        # metrics specific
        metrics = res["metrics"]
        for metric in self.get_internal_metrics():
            name, value, mtype = metric
            metrics.append((name, value, now, mtype))
        return res


    def do_loop_turn(self):
        loop_time = time.monotonic()
        with self.broks_lock:
            nb_broks = len(self.broks)
            nb_external_broks = len(self.external_module_broks)
        logger.debug("[Broks] Begin Loop: managing queue broks [%d]" % nb_broks)

        self.broks_done = 0
        # FIXME: Does it come from a structure only known from enterprise ?
        # for mod in self.modules_manager.get_internal_instances():
        #     self.local_module_stats[mod.get_name()] = 0

        # Dump modules Queues size
        external_modules = [
            external_module for external_module in self.modules_manager.instances
            if external_module.is_external
        ]
        for external_module in external_modules:
            try:
                logger.debug("[Broks] External Queue len (%s): %s" % (
                    external_module.get_name(), external_module.to_q.qsize()
                ))
            except Exception as exp:
                logger.debug("External Queue len (%s): Exception! %s" % (external_module.get_name(), exp))

        # Begin to clean modules
        self.check_and_del_zombie_modules()

        # Maybe the arbiter ask us to wait for a new conf
        # If true, we must restart all...
        if self.cur_conf is None:
            # Clean previous run from useless objects and close modules
            self.clean_previous_run()

            self.wait_for_initial_conf()
            # we may have been interrupted or so; then
            # just return from this loop turn
            if not self.new_conf:
                return
            self.setup_new_conf()

        # Now we check if arbiter speak to us in the pyro_daemon.
        # If so, we listen for it
        # When it pushes conf to us, we reinit connections
        self.watch_for_new_conf(0.0)
        if self.new_conf:
            if self.graceful_enabled and self.switch_process() is True:
                # Child successfully spawned, we're exiting
                return
            self.setup_new_conf()

        # Maybe the last loop we raised some broks internally we should
        # integrate them in broks
        self.interger_internal_broks()
        # Also reap broks sent from the arbiters
        self.interger_arbiter_broks()

        # Main job, go get broks in our distants daemons
        _t = time.time()
        self.get_new_broks(type='scheduler')
        statsmgr.timing('core.broker.get-new-broks.scheduler', time.time() - _t, 'perf')
        self.get_new_broks_of_satellites()

        # After the broks of the others, because they can have its hosts now
        self.forget_removed_schedulers()

        # We will works this turn with a copy of the broks, so we won't be
        # impacted by possible other threads (modules or so)
        with self.broks_lock:
            broks = copy.copy(self.broks)
            to_send = list(self.external_module_broks)
            self.broks = deque()
            self.external_module_broks = deque()

        # and for external queues
        # REF: doc/broker-modules.png (3)
        # We put to external queues broks that was not already send
        t0 = time.time()
        # We are sending broks as a big list, more efficient than one by one
        queues = self.modules_manager.get_external_to_queues()

        for q in queues:
            try:
                q.put(to_send)
            # we catch but the kill detector on the next loop will detect the
            # fail module and will manage it
            except Exception:
                logger.error(
                    'FAIL TO PUSH DATA TO EXTERNAL MODULE  this module will '
                    'be detected and restart.'
                )

        statsmgr.timing('core.broker.put-to-external-queue', time.time() - t0, 'perf')
        logger.debug("[Broks] Time to send [%s] broks to module ([%.3f] secs)" % (len(to_send), time.time() - t0))

        start = time.monotonic()
        while len(broks) != 0:
            now = time.monotonic()

            # Do not 'manage' more than 1s, we must get new broks
            # every 1s
            if now - start > 1:
                # so we must remerge our last broks with the main broks to do not
                # lost them
                with self.broks_lock:
                    logger.debug(
                        'Cannot manage all remaining broks [%d] in a loop '
                        'turn, push bask this broks in the queue.' % len(broks)
                    )
                    # extendleft() adds them one by one, so in reverse order
                    self.broks.extendleft(reversed(broks))
                break

            try:
                b = broks.popleft()
            except IndexError:  # no more broks, maybe a daemon stop, not a problem, catch it
                break

            # Ok, we can get the brok, and doing something with it
            # REF: doc/broker-modules.png (4-5)
            # We un serialize the brok before consume it
            b.prepare()
            _t = time.time()
            self.manage_brok(b)
            statsmgr.timing('core.broker.manage-brok', time.time() - _t, 'perf')

        # Maybe external modules raised 'objects' we should get them
        nb_object_get = self.get_objects_from_from_queues()
        logger.debug(
            '[stats] nb object get control queues of external module [%d]' %
            nb_object_get
        )

        # Say to modules it's a new tick :)
        self.hook_point('tick')

        logger.debug('[stats] broks done this loop %d/%d' % (self.broks_done, nb_broks))

        time.sleep(max(0.01, min(1.0, 1.0 - (time.monotonic() - loop_time))))
        # Checks if memory consumption did not exceed allowed thresold
        self.check_memory_usage()


    #  Main function, will loop forever
    def main(self):
        try:
            self.load_config_file()

            self.init_log_level(self.log_level)

            for line in self.get_header():
                logger.info(line)

            logger.info("[Broker] Using working directory: %s", os.path.abspath(self.workdir))

            # Look if we are enabled or not. If ok, start the daemon mode
            self.look_for_early_exit()
            self.load_parent_config()
            self.do_daemon_init_and_start()
            abandon_requests_if(self.must_abandon_requests)
            self.load_modules_manager()

            self.uri2 = self.http_daemon.register(self.interface)
            logger.debug("The Arbiter uri it at %s", self.uri2)

            self.uri3 = self.http_daemon.register(self.istats)

            #  We wait for initial conf
            self.wait_for_initial_conf()
            if not self.new_conf:
                self.request_stop()

            self.setup_new_conf()

            # Do the modules part, we have our modules in self.modules
            # REF: doc/broker-modules.png (1)
            self.hook_point('load_retention')

            # Now the main loop
            self.do_mainloop()

        except Exception:
            self.print_unrecoverable(traceback.format_exc())
            raise
