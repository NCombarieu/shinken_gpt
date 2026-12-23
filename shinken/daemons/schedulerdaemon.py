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
import signal
import time
import traceback
import pickle
from shinken.safepickle import SafeUnpickler
import zlib
import base64
from collections import deque

import bottle

from shinken.action import Action
from shinken.scheduler import Scheduler, only_logs
from shinken.macroresolver import MacroResolver
from shinken.external_command import ExternalCommandManager
from shinken.http_client import abandon_requests_if
from shinken.daemon import Daemon
from shinken.property import PathProp, IntegerProp
from shinken.log import logger
from shinken.satellite import BaseSatellite, IForArbiter as IArb, Interface
from shinken.util import nighty_five_percent, parse_memory_expr, free_memory
from shinken.stats import statsmgr


# Interface for Workers

class IChecks(Interface):
    """ Interface for Workers:
They connect here and see if they are still OK with our running_id,
if not, they must drop their checks """

    # poller or reactionner is asking us our running_id
    # def get_running_id(self):
    #    return self.running_id

    # A list sent in the URL is a text with commas: a substring test on it would
    # give the checks of the tag "dmz" to a poller tagged "dmz2"
    @staticmethod
    def _to_list(val):
        if isinstance(val, str):
            return [elt.strip() for elt in val.split(',') if elt.strip()]
        return val

    # poller or reactionner ask us actions
    def get_checks(self, do_checks=False, do_actions=False, poller_tags=['None'],
                   reactionner_tags=['None'], worker_name='none',
                   module_types=['fork'], max_actions=None):
        # print "We ask us checks"
        do_checks = (do_checks == 'True')
        do_actions = (do_actions == 'True')
        if max_actions is not None:
            try:
                max_actions = int(max_actions)
            except ValueError:
                logger.error("Invalid max_actions in get_checks, should be an "
                             "integer. Igored.")
                max_actions = None
        res = self.app.get_to_run_checks(do_checks, do_actions, self._to_list(poller_tags),
                                         self._to_list(reactionner_tags), worker_name,
                                         self._to_list(module_types), max_actions)
        # print "Sending %d checks" % len(res)
        self.app.nb_checks_send += len(res)

        return base64.b64encode(zlib.compress(pickle.dumps(res), 2))
        # return zlib.compress(pickle.dumps(res), 2)
    get_checks.encode = 'raw'


    # poller or reactionner are putting us results
    def put_results(self, results):
        nb_received = len(results)
        self.app.nb_check_received += nb_received
        if nb_received != 0:
            logger.debug("Received %d results", nb_received)
        for result in results:
            result.set_type_active()
        with self.app.waiting_results_lock:
            self.app.waiting_results.extend(results)

        # for c in results:
        # self.sched.put_results(c)
        return True
    put_results.method = 'post'
    put_results.need_lock = False


class IBroks(Interface):
    """ Interface for Brokers:
They connect here and get all broks (data for brokers). Data must be ORDERED!
(initial status BEFORE update...) """

    # A broker ask us broks
    def get_broks(self, bname, broks_batch=0):
        # Maybe it was not registered as it should, if so,
        # do it for it
        if bname not in self.app.brokers:
            self.fill_initial_broks(bname)

        try:
            broks_batch = int(broks_batch)
        except (TypeError, ValueError):
            logger.error("Invalid broks_batch in get_broks, should be an "
                         "integer. Ignored.")
            broks_batch = 0

        # Now get the broks for this specific broker
        res = self.app.get_broks(bname, broks_batch)
        # got only one global counter for broks
        self.app.nb_broks_send += len(res)
        # we do not more have a full broks in queue
        self.app.brokers[bname]['has_full_broks'] = False
        return base64.b64encode(zlib.compress(pickle.dumps(res), 2))
        # return zlib.compress(pickle.dumps(res), 2)
    get_broks.encode = 'raw'


    # A broker is a new one, if we do not have
    # a full broks, we clean our broks, and
    # fill it with all new values. But it did not have the lines of log
    # that wait here: it was stopped, or its module was
    def fill_initial_broks(self, bname):
        if bname not in self.app.brokers:
            logger.info("A new broker just connected : %s", bname)
            self.app.brokers[bname] = {'broks': self.app.waiting_logs.pop(bname, []),
                                       'has_full_broks': False}
        e = self.app.brokers[bname]
        if not e['has_full_broks']:
            e['broks'][:] = only_logs(e['broks'])
            self.app.limit_broks(e['broks'])
            self.app.fill_initial_broks(bname, with_logs=True)


class IStats(Interface):
    """
    Interface for various stats about scheduler activity
    """

    doc = '''Get raw stats from the daemon:
  * nb_scheduled: number of scheduled checks (to launch in the future)
  * nb_inpoller: number of check take by the pollers
  * nb_zombies: number of zombie checks (should be close to zero)
  * nb_notifications: number of notifications+event handlers
  * latency: avg,min,max latency for the services (should be <10s)
'''
    def get_raw_stats(self):
        sched = self.app.sched
        res = {}
        res['nb_scheduled'] = len([c for c in sched.checks.values() if c.status == 'scheduled'])
        res['nb_inpoller'] = len([c for c in sched.checks.values() if c.status == 'inpoller'])
        res['nb_zombies'] = len([c for c in sched.checks.values() if c.status == 'zombie'])
        res['nb_notifications'] = len(sched.actions)

        # Spare scehdulers do not have such properties
        if hasattr(sched, 'services'):
            # Get a overview of the latencies with just
            # a 95 percentile view, but lso min/max values
            latencies = [s.latency for s in sched.services]
            lat_avg, lat_min, lat_max = nighty_five_percent(latencies)
            res['latency'] = (0.0, 0.0, 0.0)
            if lat_avg:
                res['latency'] = (lat_avg, lat_min, lat_max)
        return res
    get_raw_stats.doc = doc



class IForArbiter(IArb):
    """ Interface for Arbiter. We ask him a for a conf and after that listen for instructions
        from the arbiter. The arbiter is the interface to the administrator, so we must listen
        carefully and give him the information he wants. Which could be for another scheduler """

    def __init__(self, app):
        super(IForArbiter, self).__init__(app)
        # The arbiter and each receiver send at most one by second, and wait 5 seconds or less
        # before they send one again
        self.last_batches = deque(maxlen=1000)


    # arbiter is sending us a external command.
    # it can send us global command, or specific ones
    # If it did not get our answer it sends the same batch again. A receiver too, and it gives
    # the flavor of the configuration whose hosts made it choose us
    def run_external_commands(self, cmds, batch_id=None, push_flavor=None):
        # A spare that waits, or a configuration that we did not load yet: the
        # commands would be applied to nothing, or to objects that go away
        if self.app.cur_conf is None or self.app.new_conf is not None:
            raise bottle.HTTPError(503, 'No configuration is loaded, send the commands later')
        if batch_id is not None and batch_id in self.last_batches:
            return
        if push_flavor is not None and push_flavor != self.app.cur_conf.push_flavor:
            raise bottle.HTTPError(503, 'I have another configuration, send the commands to '
                                        'the arbiter')
        if batch_id is not None:
            self.last_batches.append(batch_id)
        self.app.sched.run_external_commands(cmds)
    run_external_commands.method = 'POST'


    doc = 'Get the state of the daemon: modules, queues, number of objects, latency, commands'
    def get_stats_struct(self):
        return self.app.sched.get_stats_struct()
    get_stats_struct.doc = doc


    def put_conf(self, conf):
        self.app.sched.die()
        super(IForArbiter, self).put_conf(conf)
    put_conf.method = 'POST'


    # Call by arbiter if it thinks we are running but we must not (like
    # if I was a spare that take a conf but the master returns, I must die
    # and wait for a new conf)
    # Us: No please...
    # Arbiter: I don't care, hasta la vista baby!
    # Us: ... <- Nothing! We are dead! you didn't follow or what??
    def wait_new_conf(self):
        logger.debug("Arbiter wants me to wait for a new configuration")
        self.app.sched.die()
        super(IForArbiter, self).wait_new_conf()



# The main app class
class Shinken(BaseSatellite):

    properties = BaseSatellite.properties.copy()
    properties.update({
        'pidfile':   PathProp(default='schedulerd.pid'),
        'port':      IntegerProp(default=7768),
        'local_log': PathProp(default='schedulerd.log'),
    })

    # Create the shinken class:
    # Create a Pyro server (port = arvg 1)
    # then create the interface for arbiter
    # Then, it wait for a first configuration
    def __init__(self, config_file, is_daemon, do_replace, debug, debug_file, profile=''):

        BaseSatellite.__init__(self, 'scheduler', config_file, is_daemon, do_replace, debug,
                               debug_file)

        # The satellites know the actions by their id only: do not give again the
        # ids of the previous run, or a late result would go to another object.
        # There is room for 100000 actions per second between two runs.
        Action.assume_at_least_id(int(time.time()) * 100000)

        self.interface = IForArbiter(self)
        self.istats = IStats(self)
        self.sched = Scheduler(self)

        self.ichecks = None
        self.ibroks = None
        self.must_run = True
        # The configuration that the main loop of the scheduler uses
        self.running_conf = None

        # Now the interface
        self.uri = None
        self.uri2 = None

        # And possible links for satellites
        # from now only pollers
        self.pollers = {}
        self.reactionners = {}
        self.brokers = {}


    def do_stop(self):
        if self.http_daemon:
            if self.ibroks:
                self.http_daemon.unregister(self.ibroks)
            if self.ichecks:
                self.http_daemon.unregister(self.ichecks)
        super(Shinken, self).do_stop()


    def compensate_system_time_change(self, difference):
        """ Compensate a system time change of difference for all hosts/services/checks/notifs """
        logger.warning("A system time change of %d has been detected. Compensating...", difference)
        # We only need to change some value
        self.program_start = max(0, self.program_start + difference)

        if not hasattr(self.sched, "conf"):
            # Race condition where time change before getting conf
            return

        # Then we compensate all host/services
        for h in self.sched.hosts:
            h.compensate_system_time_change(difference)
        for s in self.sched.services:
            s.compensate_system_time_change(difference)

        # What is already scheduled must match its timeperiod. But maybe there is no
        # valid time any more, or there was none: the check was forced, or asked by a
        # dependency. So keep it, the period is for the next one.
        def new_time(t_to_go, period):
            new_t = max(0, t_to_go + difference)
            return (period and period.get_next_valid_time_from_t(new_t)) or new_t

        # Now all checks and actions
        for c in self.sched.checks.values():
            # Already launch checks should not be touch
            if c.status == 'scheduled' and c.t_to_go is not None:
                ref = c.ref
                period, next_chk = 'check_period', 'next_chk'
                if c.check_variant != ref.default_check_variant:
                    period = '%s_check_period' % c.check_variant
                    next_chk = 'next_%s_chk' % c.check_variant
                c.t_to_go = new_time(c.t_to_go, getattr(ref, period))
                # The one of a dependency is not the next one of its item
                if not c.dependency_check:
                    setattr(ref, next_chk, c.t_to_go)

        # Now all checks and actions
        for c in self.sched.actions.values():
            # Already launch checks should not be touch
            if c.status == 'scheduled' and c.t_to_go is not None:
                period = None
                # Notification should be check with notification_period. The scheduler
                # looks at it again before it sends something
                if c.is_a == 'notification':
                    period = c.ref.notification_period
                    # And got a creation_time variable too
                    c.creation_time = c.creation_time + difference
                    c.due_at = max(0, c.due_at + difference)
                    # 0 has another meaning, see Notification
                    for prop in ('blocked_at', 'free_since'):
                        if getattr(c, prop):
                            setattr(c, prop, max(1, getattr(c, prop) + difference))
                c.t_to_go = new_time(c.t_to_go, period)

    def manage_signal(self, sig, frame):
        logger.warning("Received a SIGNAL %s", sig)
        # If we got USR1, just dump memory
        if sig == signal.SIGUSR1:
            self.sched.need_dump_memory = True
        elif sig == signal.SIGUSR2:  # usr2, dump objects
            self.sched.need_objects_dump = True
        else:  # if not, die :)
            self.sched.die()
            self.must_run = False
            Daemon.manage_signal(self, sig, frame)


    def do_loop_turn(self):
        # Ok, now the conf
        if not self.new_conf:
            self.wait_for_initial_conf()
            # What came meanwhile is for the configuration that we gave back
            self.sched.forget_results()
        if not self.new_conf:
            return
        logger.info("New configuration received")
        self.setup_new_conf()
        logger.info("New configuration loaded")
        # A signal during the load stopped the scheduler, but the load prepares it to run
        if self.interrupted:
            return
        self.running_conf = self.conf
        self.sched.run()
        self.running_conf = None
        if self.new_conf and self.graceful_enabled:
            self.switch_process()


    def setup_new_conf(self):
        pk = self.new_conf
        conf_raw = pk['conf']
        override_conf = pk['override_conf']
        modules = pk['modules']
        satellites = pk['satellites']
        instance_name = pk['instance_name']
        push_flavor = pk['push_flavor']
        skip_initial_broks = pk['skip_initial_broks']
        accept_passive_unknown_check_results = pk['accept_passive_unknown_check_results']
        statsd_host = pk['statsd_host']
        statsd_port = pk['statsd_port']
        statsd_prefix = pk['statsd_prefix']
        statsd_enabled = pk['statsd_enabled']
        statsd_interval = pk['statsd_interval']
        statsd_types = pk['statsd_types']
        statsd_pattern = pk['statsd_pattern']
        harakiri_threshold = parse_memory_expr(pk['harakiri_threshold'])

        # horay, we got a name, we can set it in our stats objects
        statsmgr.register(self.sched, instance_name, 'scheduler',
                          statsd_host=statsd_host,
                          statsd_port=statsd_port,
                          statsd_prefix=statsd_prefix,
                          statsd_enabled=statsd_enabled,
                          statsd_interval=statsd_interval,
                          statsd_types=statsd_types,
                          statsd_pattern=statsd_pattern)

        t0 = time.time()
        conf = SafeUnpickler.loads(conf_raw)
        logger.debug("Conf received at %d. Unserialized in %d secs", t0, time.time() - t0)

        if harakiri_threshold is not None:
            self.raw_conf = self.new_conf
        else:
            self.raw_conf = None
        if self.aggressive_memory_management:
            free_memory()

        # Tag the conf with our data
        conf.push_flavor = push_flavor
        conf.instance_name = instance_name
        conf.skip_initial_broks = skip_initial_broks
        conf.accept_passive_unknown_check_results = accept_passive_unknown_check_results

        self.conf = conf
        self.cur_conf = conf
        self.new_conf = None
        self.override_conf = override_conf
        self.modules = modules
        self.satellites = satellites
        self.harakiri_threshold = harakiri_threshold
        # self.pollers = self.app.pollers

        if self.conf.human_timestamp_log:
            logger.set_human_format()

        # Now We create our pollers, and forget the ones of the previous configuration
        self.pollers = {}
        for pol_id in satellites['pollers']:
            p = satellites['pollers'][pol_id]
            self.pollers[pol_id] = p

            if p['name'] in override_conf['satellitemap']:
                p = dict(p)  # make a copy
                p.update(override_conf['satellitemap'][p['name']])

            proto = 'http'
            if p['use_ssl']:
                proto = 'https'
            uri = '%s://%s:%s/' % (proto, p['address'], p['port'])
            self.pollers[pol_id]['uri'] = uri
            self.pollers[pol_id]['last_connection'] = 0

        # Now We create our reactionners
        self.reactionners = {}
        for reac_id in satellites['reactionners']:
            reac = satellites['reactionners'][reac_id]
            self.reactionners[reac_id] = reac

            if reac['name'] in override_conf['satellitemap']:
                reac = dict(reac)  # make a copy
                reac.update(override_conf['satellitemap'][reac['name']])

            proto = 'http'
            if reac['use_ssl']:
                proto = 'https'
            uri = '%s://%s:%s/' % (proto, reac['address'], reac['port'])
            self.reactionners[reac_id]['uri'] = uri
            self.reactionners[reac_id]['last_connection'] = 0


        # First mix conf and override_conf to have our definitive conf
        for prop in self.override_conf:
            # print "Overriding the property %s with value %s" % (prop, self.override_conf[prop])
            val = self.override_conf[prop]
            setattr(self.conf, prop, val)

        if self.conf.use_timezone != '':
            logger.debug("Setting our timezone to %s", str(self.conf.use_timezone))
            os.environ['TZ'] = self.conf.use_timezone
            time.tzset()

        if len(self.modules) != 0:
            logger.debug("I've got %s modules", str(self.modules))

        # TODO: if scheduler had previous modules instanciated it must clean them!
        self.modules_manager.set_modules(self.modules)
        self.do_load_modules()

        # give it an interface
        # But first remove previous interface if exists
        if self.ichecks is not None:
            logger.debug("Deconnecting previous Check Interface")
            self.http_daemon.unregister(self.ichecks)
        # Now create and connect it
        self.ichecks = IChecks(self.sched)
        self.http_daemon.register(self.ichecks)
        logger.debug("The Scheduler Interface uri is: %s", self.uri)

        # Same for Broks
        if self.ibroks is not None:
            logger.debug("Deconnecting previous Broks Interface")
            self.http_daemon.unregister(self.ibroks)
        # Create and connect it
        self.ibroks = IBroks(self.sched)
        self.http_daemon.register(self.ibroks)

        logger.info("Loading configuration.")
        self.conf.explode_global_conf()

        # we give sched it's conf
        self.sched.reset()
        self.sched.load_conf(self.conf)
        self.sched.load_satellites(self.pollers, self.reactionners)

        # We must update our Config dict macro with good value
        # from the config parameters
        self.sched.conf.fill_resource_macros_names_macros()
        # print "DBG: got macros", self.sched.conf.macros

        # Creating the Macroresolver Class & unique instance
        m = MacroResolver()
        m.init(self.conf)

        # self.conf.dump()
        # self.conf.quick_debug()

        # Now create the external commander
        # it's a applyer: it role is not to dispatch commands,
        # but to apply them
        e = ExternalCommandManager(self.conf, 'applyer')

        # Scheduler need to know about external command to
        # activate it if necessary
        self.sched.load_external_command(e)

        # External command need the sched because he can raise checks
        e.load_scheduler(self.sched)

        # We clear our schedulers managed (it's us :) )
        # and set ourself in it
        self.schedulers = {self.conf.instance_id: self.sched}

    # Suicide service if memory threshold has been exceeded
    def check_memory_usage(self):
        super(Shinken, self).check_memory_usage()
        if self.new_conf is not None:
            self.sched.die()

    # Give the arbiter the data about what I manage
    # for me it's just my instance_id and my push flavor
    def what_i_managed(self):
        # Called without the global lock
        # If we must give our configuration back, we have it until our retention is
        # saved: the other scheduler may load it
        new_conf, conf = self.new_conf, self.running_conf or self.cur_conf
        # I have it, I will use it in a moment: it must not be given to someone else.
        # An old arbiter does not give its id
        if new_conf is not None and 'instance_id' in new_conf:
            return {new_conf['instance_id']: new_conf['push_flavor']}
        if conf is None:
            return {}
        return {conf.instance_id: conf.push_flavor}

    # our main function, launch after the init
    def main(self):
        try:
            self.load_config_file()
            self.init_log_level(self.log_level)

            self.look_for_early_exit()
            self.load_parent_config()
            self.do_daemon_init_and_start()
            abandon_requests_if(self.must_abandon_requests)
            self.load_modules_manager()
            self.http_daemon.register(self.interface)
            self.http_daemon.register(self.istats)

            # self.inject = Injector(self.sched)
            # self.http_daemon.register(self.inject)

            self.http_daemon.unregister(self.interface)
            self.uri = self.http_daemon.uri
            logger.info("[scheduler] General interface is at: %s", self.uri)
            self.do_mainloop()
        except Exception:
            self.print_unrecoverable(traceback.format_exc())
            raise
