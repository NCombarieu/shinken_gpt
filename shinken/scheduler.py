#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#     Gabes Jean, naparuba@gmail.com
#     Gerhard Lausser, Gerhard.Lausser@consol.de
#     Gregory Starck, g.starck@gmail.com
#     Hartmut Goebel, h.goebel@goebel-consult.de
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

import copy
import time
import os
import tempfile
import traceback
from collections import Counter
from shinken.safepickle import SafeUnpickler

import threading

from shinken.action import Action
from shinken.external_command import ExternalCommand
from shinken.check import Check
from shinken.commandcall import CommandCall
from shinken.notification import Notification
from shinken.eventhandler import EventHandler
from shinken.brok import Brok
from shinken.downtime import Downtime
from shinken.contactdowntime import ContactDowntime
from shinken.comment import Comment, new_id
from shinken.acknowledge import Acknowledge
from shinken.log import logger
from shinken.util import nighty_five_percent, get_memory
from shinken.load import Load
from shinken.http_client import HTTPClient, HTTPExceptions, HTTPNotReady
from shinken.stats import statsmgr
from shinken.misc.common import DICT_MODATTR, RateLimiter


# Seconds to wait for the result of a notification, if the orphans are disabled for the checks
LOST_NOTIFICATION_DELAY = 300


def only_logs(broks):
    """The broks to keep for a broker that will get all the objects again.

    The alerts and the notifications are in the lines of log: the history of Livestatus has no
    other source. The other broks are older than the state of the objects.
    """
    return [b for b in broks if b.type == 'log']


class Scheduler(object):
    """Please Add a Docstring to describe the class here"""

    # Seconds before we send actions again to a passive satellite that does not take them
    PASSIVE_REFUSAL_DELAY = 5
    # Lines of log that wait for a broker that is stopped. With many objects there can be more
    MAX_WAITING_LOGS = 10000

    def __init__(self, scheduler_daemon):
        '''
        :type scheduler_daemon: shinken.daemons.schedulerdaemon.Shinken
        '''
        self.sched_daemon = scheduler_daemon
        # When set to false by us, we die and arbiter launch a new Scheduler
        self.must_run = True

        # protect this uniq list
        self.waiting_results_lock = threading.RLock()
        self.waiting_results = []  # satellites returns us results
        # and to not wait for them, we put them here and
        # use them later

        # For each host or service, its passive results that came while another one was not read:
        # their dates, exit statuses and outputs
        self.next_passive_results = {}

        # Every N seconds we call functions like consume, del zombies
        # etc. All of theses functions are in recurrent_works with the
        # every tick to run. So must be an integer > 0
        # The order is important, so make key an int.
        # TODO: at load, change value by configuration one (like reaper time, etc)
        self.recurrent_works = {
            0: ('update_downtimes_and_comments', self.update_downtimes_and_comments, 1),
            1: ('schedule', self.schedule, 1),  # just schedule
            # The results of the commands too, before a message leaves: the one of a service must
            # know the state of its host
            2: ('get_new_results', self.get_new_actions, 1),
            3: ('consume_results', self.consume_results, 1),  # incorporate checks and dependencies

            # now get the news actions (checks, notif) raised
            4: ('get_new_actions', self.get_new_actions, 1),
            5: ('get_new_broks', self.get_new_broks, 1),  # and broks
            6: ('scatter_master_notifications', self.scatter_master_notifications, 1),
            7: ('delete_zombie_checks', self.delete_zombie_checks, 1),
            8: ('delete_zombie_actions', self.delete_zombie_actions, 1),
            # 3: (self.delete_unwanted_notifications, 1),
            9: ('check_freshness', self.check_freshness, 10),
            10: ('clean_caches', self.clean_caches, 1),
            11: ('update_retention_file', self.update_retention_file, 3600),
            12: ('check_orphaned', self.check_orphaned, 60),
            # For NagVis like tools: update our status every 10s
            13: ('get_and_register_update_program_status_brok',
                 self.get_and_register_update_program_status_brok, 10),
            # Check for system time change. And AFTER get new checks
            # so they are changed too.
            14: ('check_for_system_time_change', self.sched_daemon.check_for_system_time_change, 1),
            # launch if need all internal checks
            15: ('manage_internal_checks', self.manage_internal_checks, 1),
            # clean some times possible overridden Queues, to do not explode in memory usage
            # every 1/4 of hour
            16: ('clean_queues', self.clean_queues, 1),
            # Look for new business_impact change by modulation every minute
            17: ('update_business_values', self.update_business_values, 60),
            # Reset the topology change flag if need
            18: ('reset_topology_change_flag', self.reset_topology_change_flag, 1),
            19: ('check_for_expire_acknowledge', self.check_for_expire_acknowledge, 1),
            20: ('send_broks_to_modules', self.send_broks_to_modules, 1),
            21: ('get_objects_from_from_queues', self.get_objects_from_from_queues, 1),
            # A module of the scheduler can also ask for a reload
            22: ('check_admin_command', self.check_admin_command, 1),
            23: ('look_for_blocked_problems', self.look_for_blocked_problems, 10),
        }

        # stats part
        self.nb_checks_send = 0
        self.nb_actions_send = 0
        self.nb_broks_send = 0
        self.nb_check_received = 0

        # For the failures of the commands that run after each check
        self.repeated_failures = RateLimiter(period=3600)

        # Log init
        logger.load_obj(self)

        self.instance_id = 0  # Temporary set. Will be erase later

        # Ours queues
        self.checks = {}
        self.actions = {}
        self.downtimes = {}
        self.contact_downtimes = {}
        self.comments = {}
        self.broks = []

        # Some flags
        self.has_full_broks = False  # have a initial_broks in broks queue?
        self.need_dump_memory = False  # set by signal 1
        self.need_objects_dump = False  # set by signal 2

        # And a dummy push flavor
        self.push_flavor = 0

        # Now fake initialize for our satellites
        self.brokers = {}
        # The lines of log of the previous configurations, for the brokers that did not come yet
        self.waiting_logs = {}
        self.pollers = {}
        self.reactionners = {}


    # The results that wait stay: during a reload, the satellites give the ones of the
    # notifications that are in progress, and the retention gives us these ones back
    def reset(self):
        self.must_run = True
        for bname, e in self.brokers.items():
            self.waiting_logs[bname] = only_logs(e['broks'])
        for o in self.checks, self.actions, self.downtimes,\
                self.contact_downtimes, self.comments,\
                self.brokers:
            o.clear()
        self.broks[:] = only_logs(self.broks)

    def iter_hosts_and_services(self):
        for what in (self.hosts, self.services):
            for elt in what:
                yield elt

    # Load conf for future use
    # we are in_test if the data are from an arbiter object like,
    # so only for tests
    def load_conf(self, conf, in_test=False):
        self.program_start = int(time.time())
        self.conf = conf
        self.hostgroups = conf.hostgroups
        self.services = conf.services
        # We need reversed list for search in the retention
        # file read
        self.services.optimize_service_search(conf.hosts)
        self.hosts = conf.hosts

        self.notificationways = conf.notificationways
        self.checkmodulations = conf.checkmodulations
        self.macromodulations = conf.macromodulations
        self.contacts = conf.contacts
        self.contactgroups = conf.contactgroups
        self.servicegroups = conf.servicegroups
        self.timeperiods = conf.timeperiods
        self.commands = conf.commands
        self.triggers = conf.triggers
        # During an update machine by machine, an older arbiter does not know the running
        # properties added since. Without one of them, the retention can not be saved.
        for items in (self.hosts, self.services, self.contacts):
            for o in items:
                for prop, entry in o.__class__.running_properties.items():
                    if not hasattr(o, prop):
                        setattr(o, prop, copy.copy(entry.default))
        self.triggers.compile()
        self.triggers.load_objects(self)


        if not in_test:
            # Commands in the host/services/contacts are not real one
            # we must relink them
            t0 = time.time()
            self.conf.late_linkify()
            logger.debug("Late command relink in %d", time.time() - t0)

        # self.status_file = StatusFile(self)
        #  External status file
        # From Arbiter. Use for Broker to differentiate schedulers
        self.instance_id = conf.instance_id
        # Tag our hosts with our instance_id
        for h in self.hosts:
            h.instance_id = conf.instance_id
        for s in self.services:
            s.instance_id = conf.instance_id
        # self for instance_name
        self.instance_name = conf.instance_name
        # and push flavor
        self.push_flavor = conf.push_flavor

        # To know, at each save, what the external commands changed
        self.configured_program_state = self.get_program_state()

        # Now we can update our 'ticks' for special calls
        # like the retention one, etc
        self.update_recurrent_works_tick('update_retention_file',
                                         self.conf.retention_update_interval * 60)
        self.update_recurrent_works_tick('clean_queues', self.conf.cleaning_queues_interval)


    # Update the 'tick' for a function call in our
    # recurrent work
    def update_recurrent_works_tick(self, f_name, new_tick):
        for i in self.recurrent_works:
            (name, f, old_tick) = self.recurrent_works[i]
            if name == f_name:
                logger.debug("Changing the tick to %d for the function %s", new_tick, name)
                self.recurrent_works[i] = (name, f, new_tick)


    # Load the pollers from our app master
    def load_satellites(self, pollers, reactionners):
        self.pollers = pollers
        self.reactionners = reactionners


    # Oh... Arbiter want us to die... To launch a new Scheduler
    # "Mais qu'a-t-il de plus que je n'ais pas?"
    # "But.. On which point it is better than me?"
    def die(self):
        self.must_run = False


    def dump_objects(self):
        # A name that nobody can guess and mode 0600: the directory is public
        fd, p = tempfile.mkstemp(prefix='scheduler-obj-dump-')
        logger.info('Opening the DUMP FILE %s', p)
        try:
            f = os.fdopen(fd, 'w', encoding='utf-8')
            f.write('Scheduler DUMP at %d\n' % time.time())
            for c in self.checks.values():
                s = 'CHECK: %s:%s:%s:%s:%s:%s\n' % \
                    (c.id, c.status, c.t_to_go, c.poller_tag, c.command, c.worker)
                f.write(s)
            for a in self.actions.values():
                s = '%s: %s:%s:%s:%s:%s:%s\n' % \
                    (a.__class__.my_type.upper(), a.id, a.status,
                     a.t_to_go, a.reactionner_tag, a.command, a.worker)
                f.write(s)
            for b in self.broks:
                s = 'BROK: %s:%s\n' % (b.id, b.type)
                f.write(s)
            f.close()
        except Exception as exp:
            logger.error("Error in writing the dump file %s : %s", p, str(exp))


    def dump_config(self):
        fd, p = tempfile.mkstemp(prefix='scheduler-conf-dump-')
        logger.info('Opening the DUMP FILE %s', p)
        try:
            f = os.fdopen(fd, 'w', encoding='utf-8')
            f.write('Scheduler config DUMP at %d\n' % time.time())
            self.conf.dump(f)
            f.close()
        except Exception as exp:
            logger.error("Error in writing the dump file %s : %s", p, str(exp))

    # Load the external command
    def load_external_command(self, e):
        self.external_command = e


    def check_admin_command(self):
        self.external_command.check_admin_command()


    # We've got activity in the fifo, we get and run commands
    def run_external_commands(self, cmds):
        for command in cmds:
            self.run_external_command(command)


    def run_external_command(self, command):
        logger.debug("scheduler resolves command '%s'", command)
        ext_cmd = ExternalCommand(command)
        self.external_command.resolve_command(ext_cmd)


    # Add_Brok is a bit more complex than the others, because
    # on starting, the broks are put in a global queue : self.broks
    # then when the first broker connect, it will generate initial_broks
    # in it's own queue (so bname != None).
    # and when in "normal" run, we just need to put the brok to all queues
    def add_Brok(self, brok, bname=None):
        # For brok, we TAG brok with our instance_id
        brok.instance_id = self.instance_id
        # Maybe it's just for one broker
        if bname:
            self.brokers[bname]['broks'].append(brok)
        else:
            # If there are known brokers, give it to them
            if len(self.brokers) > 0:
                # Or maybe it's for all
                for bname in self.brokers:
                    self.brokers[bname]['broks'].append(brok)
            else:  # no brokers? maybe at startup for logs
                # we will put in global queue, that the first broker
                # connection will get all
                self.broks.append(brok)


    def add_Notification(self, notif):
        self.actions[notif.id] = notif
        # A notification ask for a brok
        if notif.contact is not None:
            b = notif.get_initial_status_brok()
            self.add(b)


    def add_Check(self, c):
        self.checks[c.id] = c
        # A new check means the host/service changes its next_check
        # need to be refreshed
        self.add_waiting_broks(c.ref)
        b = c.ref.get_next_schedule_brok()
        self.add(b)


    def add_EventHandler(self, action):
        # print "Add an event Handler", elt.id
        self.actions[action.id] = action


    def add_Downtime(self, dt):
        self.downtimes[dt.id] = dt
        if dt.extra_comment:
            self.add_Comment(dt.extra_comment)


    def add_ContactDowntime(self, contact_dt):
        self.contact_downtimes[contact_dt.id] = contact_dt


    def add_Comment(self, comment):
        self.comments[comment.id] = comment
        self.get_and_register_status_brok(comment.ref)


    # Ok one of our modules send us a command? just run it!
    def add_ExternalCommand(self, ext_cmd):
        self.external_command.resolve_command(ext_cmd)


    # Schedulers have some queues. We can simplify call by adding
    # elements into the proper queue just by looking at their type
    # Brok -> self.broks
    # Check -> self.checks
    # Notification -> self.actions
    # Downtime -> self.downtimes
    # ContactDowntime -> self.contact_downtimes
    def add(self, elt):
        f = self.__add_actions.get(elt.__class__, None)
        if f:
            # print("found action for %s: %s" % (elt.__class__.__name__, f.__name__))
            f(self, elt)

    __add_actions = {
        Check:              add_Check,
        Brok:               add_Brok,
        Notification:       add_Notification,
        EventHandler:       add_EventHandler,
        Downtime:           add_Downtime,
        ContactDowntime:    add_ContactDowntime,
        Comment:            add_Comment,
        ExternalCommand:    add_ExternalCommand,
    }


    # We call the function of modules that got the
    # hook function
    # TODO: find a way to merge this and the version in daemon.py
    def hook_point(self, hook_name):
        for inst in self.sched_daemon.modules_manager.instances:
            full_hook_name = 'hook_' + hook_name
            logger.debug("hook_point: %s: %s %s",
                         inst.get_name(), str(hasattr(inst, full_hook_name)), hook_name)

            if hasattr(inst, full_hook_name):
                f = getattr(inst, full_hook_name)
                try:
                    f(self)
                except Exception as exp:
                    logger.error("The instance %s raise an exception %s."
                                 "I disable it and set it to restart it later",
                                 inst.get_name(), str(exp))
                    logger.error("Exception trace follows: %s", traceback.format_exc())
                    self.sched_daemon.modules_manager.set_to_restart(inst)


    # Remove the oldest broks of a queue that is too long: the last states are the good ones. The
    # lines of log have their own limit, see only_logs(). Return the number of broks that are lost
    def limit_broks(self, broks):
        max_states = 5 * (len(self.hosts) + len(self.services))
        limits = {True: max(max_states, self.MAX_WAITING_LOGS), False: max_states}
        kinds = Counter(b.type == 'log' for b in broks)
        to_drop = {is_log: kinds[is_log] - limit for is_log, limit in limits.items()}
        kept = []
        for b in broks:
            is_log = b.type == 'log'
            if to_drop[is_log] > 0:
                to_drop[is_log] -= 1
            else:
                kept.append(b)
        count = len(broks) - len(kept)
        broks[:] = kept
        return count


    # Ours queues may explode if no one ask us for elements
    # It's very dangerous: you can crash your server... and it's a bad thing :)
    # So we 'just' keep last elements: 5 of max is a good overhead
    def clean_queues(self):
        # if we set the interval at 0, we bail out
        if self.conf.cleaning_queues_interval == 0:
            return

        max_checks = 5 * (len(self.hosts) + len(self.services))
        # NB: without any contact there are still the event handlers
        max_actions = 5 * max(1, len(self.contacts)) * (len(self.hosts) + len(self.services))

        # For checks, it's not very simple:
        # For checks, they may be referred to their host/service
        # We do not just del them in the check list, but also in their service/host
        # We want id of lower than max_id - 2*max_checks
        if len(self.checks) > max_checks:
            # keys does not ensure sorted keys. Max is slow but we have no other way.
            id_max = max(self.checks.keys())
            to_del_checks = [c for c in self.checks.values() if c.id < id_max - max_checks]
            nb_checks_drops = len(to_del_checks)
            if nb_checks_drops > 0:
                logger.info("I have to del some checks (%d)..., sorry", nb_checks_drops)
            for c in to_del_checks:
                i = c.id
                elt = c.ref
                # First remove the link in host/service
                elt.remove_in_progress_check(c)
                # Then in dependent checks (I depend on, or check
                # depend on me)
                # NB: depend_on has the ids of the checks, depend_on_me has the checks
                for dependent_check in c.depend_on_me:
                    if i in dependent_check.depend_on:
                        dependent_check.depend_on.remove(i)
                for c_id in c.depend_on:
                    c_temp = self.checks.get(c_id)
                    if c_temp is not None and c in c_temp.depend_on_me:
                        c_temp.depend_on_me.remove(c)
                del self.checks[i]  # Final Bye bye ...
        else:
            nb_checks_drops = 0

        # For broks and actions, it's more simple
        # or brosk, manage global but also all brokers queue
        nb_broks_drops = self.limit_broks(self.broks)
        for e in self.brokers.values():
            count = self.limit_broks(e['broks'])
            if count > 0:
                nb_broks_drops += count
                # See get_broks()
                e['lost_broks'] = True

        if len(self.actions) > max_actions:
            id_max = max(self.actions.keys())
            id_to_del_actions = [i for i in self.actions if i < id_max - max_actions]
            nb_actions_drops = len(id_to_del_actions)
            for i in id_to_del_actions:
                # Remember to delete reference of notification in service/host
                a = self.actions[i]
                if a.is_a == 'notification':
                    a.ref.remove_in_progress_notification(a)
                del self.actions[i]
        else:
            nb_actions_drops = 0


        statsmgr.incr("scheduler.checks.dropped", nb_checks_drops, "queue")
        statsmgr.incr("scheduler.broks.dropped", nb_broks_drops, "queue")
        statsmgr.incr("scheduler.actions.dropped", nb_actions_drops, "queue")

        if nb_checks_drops != 0 or nb_broks_drops != 0 or nb_actions_drops != 0:
            logger.warning("We drop %d checks, %d broks and %d actions",
                           nb_checks_drops, nb_broks_drops, nb_actions_drops)


    # For tunning purpose we use caches but we do not want them to explode
    # So we clean them
    def clean_caches(self):
        for tp in self.timeperiods:
            tp.clean_cache()


    # Take the broks that wait in a host or in a service. Each one is a copy of the state at
    # its date: they must go to the queue before a newer one, or the brokers would come back to
    # the older state. Nothing waits in a contact.
    def add_waiting_broks(self, item):
        broks = getattr(item, 'broks', None)
        if broks:
            item.broks = []
            for b in broks:
                self.add(b)


    # Ask item (host, service or contact) an update_status
    # and add it to our broks queue
    def get_and_register_status_brok(self, item):
        self.add_waiting_broks(item)
        b = item.get_update_status_brok()
        self.add(b)


    # Ask item (host or service) a check_result_brok
    # and add it to our broks queue
    def get_and_register_check_result_brok(self, item):
        self.add_waiting_broks(item)
        b = item.get_check_result_brok()
        self.add(b)


    # We do not want this downtime id
    def del_downtime(self, dt_id):
        if dt_id in self.downtimes:
            self.downtimes[dt_id].ref.del_downtime(dt_id)
            del self.downtimes[dt_id]


    # We do not want this downtime id
    def del_contact_downtime(self, dt_id):
        if dt_id in self.contact_downtimes:
            self.contact_downtimes[dt_id].ref.del_downtime(dt_id)
            del self.contact_downtimes[dt_id]


    # We do not want this comment id
    def del_comment(self, c_id):
        if c_id in self.comments:
            self.comments[c_id].ref.del_comment(c_id)
            del self.comments[c_id]


    # We are looking for outdated acks, and if so, remove them
    def check_for_expire_acknowledge(self):
        for elt in self.iter_hosts_and_services():
            elt.check_for_expire_acknowledge()


    # We update all business_impact to look at new modulation
    # start for impacts, and so update broks status and
    # problems value too
    def update_business_values(self):
        for elt in self.iter_hosts_and_services():
            if not elt.is_problem:
                was = elt.business_impact
                elt.update_business_impact_value()
                new = elt.business_impact
                # Ok, the business_impact change, we can update the broks
                if new != was:
                    # print "The elements", i.get_name(), "change it's business_impact value"
                    self.get_and_register_status_brok(elt)

        # When all impacts and classic elements are updated,
        # we can update problems (their value depend on impacts, so
        # they must be done after)
        for elt in self.iter_hosts_and_services():
            # We first update impacts and classic elements
            if elt.is_problem:
                was = elt.business_impact
                elt.update_business_impact_value()
                new = elt.business_impact
                # Maybe one of the impacts change it's business_impact to a high value
                # and so ask for the problem to raise too
                if new != was:
                    # print "The elements", i.get_name(),
                    # print "change it's business_impact value from", was, "to", new
                    self.get_and_register_status_brok(elt)


    # The author of a custom notification, an acknowledgement or a downtime is a free text.
    # If it is a contact, fill the macros with its name and its alias.
    def set_author_contact(self, n):
        if not n.author:
            return
        contact = self.contacts.find_by_name(n.author)
        if contact is None:
            contact = next((c for c in self.contacts if c.alias == n.author), None)
        if contact is not None:
            n.author_name = contact.get_name()
            n.author_alias = contact.alias


    # Each second we search for master notification that are scatterisable and we do the job
    # we take the sons and we put them into our actions queue
    def scatter_master_notifications(self):
        now = time.time()
        for a in list(self.actions.values()):  #copy the values becausee we will add new ones
            # We only want notifications
            if a.is_a != 'notification':
                continue
            if a.status == 'scheduled' and a.is_launchable(now):
                if not a.contact:
                    # This is a "master" notification created by create_notifications.
                    # It wont sent itself because it has no contact.
                    # We use it to create "child" notifications (for the contacts and
                    # notification_commands) which are executed in the reactionner.
                    item = a.ref
                    if a.type == 'RECOVERY' and item.state != item.ok_up:
                        # It waited for the notification period and the item fails again: it is
                        # told when it comes back, or removed if this problem becomes HARD
                        continue
                    childnotifications = []
                    self.set_author_contact(a)
                    if a.options & Notification.FORCED or item.can_notify_now(a, now):
                        # If it is possible to send notifications
                        # of this type at the current time, then create
                        # a single notification for each contact of this item.
                        childnotifications = item.scatter_notification(a)
                        for c in childnotifications:
                            c.status = 'scheduled'
                            self.add(c)  # this will send a brok

                    if a.type == 'CUSTOM':
                        if not childnotifications:
                            logger.warning("The custom notification of '%s' for '%s' is not sent: "
                                           "no contact can receive it now",
                                           a.author, item.get_full_name())
                        elif a.options & Notification.INCREMENT:
                            item.set_notification_number(a.notif_nb)

                    # The problem is over, sent or not: the next one is for everybody
                    if a.type == 'RECOVERY':
                        item.notified_contacts.clear()

                    # A problem that nobody got is tried again, and with a notification_interval
                    # the others are repeated. Leave the master in the actions list, it will be
                    # found again later.
                    if a.type == 'PROBLEM' and \
                            item.plan_next_notification(a, now, childnotifications):
                        a.status = 'scheduled'
                    else:
                        # Wipe out this master notification: one problem notification is enough,
                        # and we don't repeat recover/downtime/flap/etc...
                        item.remove_in_progress_notification(a)
                        self.actions[a.id].status = 'zombie'


    def look_for_blocked_problems(self):
        """Remember what blocks the problems, even those that must be notified later."""
        now = time.time()
        for a in self.actions.values():
            if a.is_a == 'notification' and a.type == 'PROBLEM' and not a.contact:
                a.ref.watch_block(a, now)


    # Called by poller to get checks
    # Can get checks and actions (notifications and co)
    def get_to_run_checks(self, do_checks=False, do_actions=False,
                          poller_tags=['None'], reactionner_tags=['None'],
                          worker_name='none', module_types=['fork'],
                          max_actions=None, sent=True
                          ):
        """Return copies of the checks and the actions to run now, and keep them for this worker.

        :param bool sent: False if they may be refused: remember_told_contacts() is for the caller
        """
        res = []
        now = time.time()

        # As priority attribute may not exist on objects loaded from retention
        # backend, we ensure that filtering does not break
        def get_prio(o):
            return getattr(o, "priority", o.properties["priority"].default)

        # If poller want to do checks
        if do_checks:
            for c in sorted(self.checks.values(), key=get_prio):
                if max_actions is not None and len(res) >= max_actions:
                    break
                #  If the command is untagged, and the poller too, or if both are tagged
                #  with same name, go for it
                # if do_check, call for poller, and so poller_tags by default is ['None']
                # by default poller_tag is 'None' and poller_tags is ['None']
                # and same for module_type, the default is the 'fork' type
                if c.poller_tag in poller_tags and c.module_type in module_types:
                    # must be ok to launch, and not an internal one (business rules based)
                    if c.status == 'scheduled' and c.is_launchable(now) and not c.internal:
                        c.status = 'inpoller'
                        c.worker = worker_name
                        c.polled_at = now
                        # We do not send c, because it is a link (c.ref) to
                        # host/service and poller do not need it. It only
                        # need a shell with id, command and defaults
                        # parameters. It's the goal of copy_shell
                        res.append(c.copy_shell())

        # If reactionner want to notify too
        if do_actions:
            for a in sorted(self.actions.values(), key=get_prio):
                if max_actions is not None and len(res) >= max_actions:
                    break
                is_master = (a.is_a == 'notification' and not a.contact)

                if not is_master:
                    # if do_action, call the reactionner,
                    # and so reactionner_tags by default is ['None']
                    # by default reactionner_tag is 'None' and reactionner_tags is ['None'] too
                    # So if not the good one, loop for next :)
                    if a.reactionner_tag not in reactionner_tags:
                        continue

                    # same for module_type
                    if a.module_type not in module_types:
                        continue

                # And now look for can launch or not :)
                if a.status == 'scheduled' and a.is_launchable(now):
                    if not is_master:
                        # This is for child notifications and eventhandlers
                        a.status = 'inpoller'
                        a.worker = worker_name
                        a.polled_at = now
                        if sent:
                            self.remember_told_contacts(a)
                        new_a = a.copy_shell()
                        res.append(new_a)
        return res


    def remember_told_contacts(self, action):
        """The recovery is for the contacts who are told of the problem.

        If it comes before the reactionner takes the message, it cancels this message.
        """
        if action.is_a == 'notification' and action.type == 'PROBLEM':
            action.ref.notified_contacts.add(action.contact)


    # Called by poller and reactionner to send result
    def put_results(self, c):
        if c.is_a == 'notification':
            # We will only see childnotifications here
            try:
                timeout = False
                if c.status == 'timeout':
                    # Unfortunately the remove_in_progress_notification
                    # sets the status to zombie, so we need to save it here.
                    timeout = True
                    execution_time = c.execution_time

                # Add protection for strange charset
                if isinstance(c.output, bytes):
                    c.output = c.output.decode('utf8', 'ignore')

                self.actions[c.id].get_return_from(c)
                item = self.actions[c.id].ref
                item.remove_in_progress_notification(c)
                self.actions[c.id].status = 'zombie'
                # c.check_time comes from the clock of the reactionner, that can be wrong: use
                # the date when it took the notification
                notification = self.actions[c.id]
                item.last_notification = getattr(notification, 'polled_at', notification.t_to_go)

                # And we ask the item to update it's state
                self.get_and_register_status_brok(item)

                # If we' ve got a problem with the notification, raise a Warning log
                if timeout:
                    self.log_failure_of_notification(
                        self.actions[c.id], "timed out after %d seconds" % int(execution_time))
                elif c.exit_status != 0:
                    self.log_failure_of_notification(
                        self.actions[c.id],
                        "raised an error (exit code=%d): '%s'" % (c.exit_status, c.output))

            except KeyError as exp:  # bad number for notif, not that bad
                logger.warning('put_results:: get unknown notification : %s ', str(exp))

            except AttributeError as exp:  # bad object, drop it
                logger.warning('put_results:: get bad notification : %s ', str(exp))
        elif c.is_a == 'check':
            try:
                check = self.checks[c.id]
                # A passive result, or a command, ended this check while the poller ran it. One
                # turn later, it is not even in our list
                if check.status in ('waitconsume', 'havetoresolvedep', 'zombie'):
                    return
                if c.status == 'timeout':
                    c.output = "(%s Check Timed Out)" %\
                               check.ref.__class__.my_type.capitalize()
                    c.long_output = c.output
                    c.exit_status = self.conf.timeout_exit_status
                check.get_return_from(c)
                check.status = 'waitconsume'
            except KeyError as exp:
                pass


        elif c.is_a == 'eventhandler':
            try:
                old_action = self.actions[c.id]
                old_action.status = 'zombie'
            except KeyError:  # cannot find old action
                return
            self.log_failure_of_event_handler(old_action, c)

            # If it's a snapshot we should get the output an export it
            if c.is_snapshot:
                old_action.get_return_from(c)
                b = old_action.ref.get_snapshot_brok(old_action.output, old_action.exit_status)
                self.add(b)
        else:
            logger.error("The received result type in unknown! %s", str(c.is_a))


    def log_failure_of_notification(self, notification, failure):
        """Say which message was not sent.

        :param Notification notification: the one of a contact
        :param str failure: what happened to its command
        """
        item = notification.ref
        # The command can hold passwords: not for everybody who reads the logs
        logger.warning("The notification command '%s' for contact '%s' and %s '%s' %s",
                       notification.command_call.get_command_name(),
                       notification.contact.get_name(), item.my_type, item.get_full_name(),
                       failure)
        logger.debug("The command that failed is: %s", notification.command)


    def log_failure_of_event_handler(self, action, result):
        """The reactionner only runs the commands: nobody else can tell that one failed."""
        kind = action.type or 'event handler'
        if action.is_snapshot:
            kind = 'snapshot'
        item = action.ref
        if result.status == 'timeout':
            failure = "timed out after %d seconds" % int(result.execution_time)
        elif result.exit_status != 0:
            failure = "raised an error (exit code=%d): '%s'" % (result.exit_status, result.output)
        else:
            return
        # These ones run after each check
        if action.type and not self.repeated_failures.allows((item.my_type, action.type)):
            return
        # The command can hold passwords: not for everybody who reads the logs
        logger.warning("%s %s of '%s' %s", item.my_type.capitalize(), kind,
                       item.get_full_name(), failure)
        logger.debug("The command that failed is: %s", action.command)


    # Get the good tabs for links regarding to the kind. If unknown, return None
    def get_links_from_type(self, type):
        t = {'poller': self.pollers, 'reactionner': self.reactionners}
        if type in t:
            return t[type]
        return None


    # Check if we do not connect to often to this
    def is_connection_try_too_close(self, elt):
        now = time.monotonic()
        last_connection = elt['last_connection']
        if now - last_connection < 5:
            return True
        return False


    # initialize or re-initialize connection with a poller
    # or a reactionner
    def pynag_con_init(self, id, type='poller'):
        # Get good links tab for looping..
        links = self.get_links_from_type(type)
        if links is None:
            logger.debug("Unknown '%s' type for connection!", type)
            return

        # We want only to initiate connections to the passive
        # pollers and reactionners
        passive = links[id]['passive']
        if not passive:
            return

        # If we try to connect too much, we slow down our tests
        if self.is_connection_try_too_close(links[id]):
            return

        # Ok, we can now update it
        links[id]['last_connection'] = time.monotonic()

        logger.debug("Init connection with %s", links[id]['uri'])

        uri = links[id]['uri']
        try:
            links[id]['con'] = HTTPClient(uri=uri, strong_ssl=links[id]['hard_ssl_name_check'])
            con = links[id]['con']
        except HTTPExceptions as exp:
            logger.warning("Connection problem to the %s %s: %s", type, links[id]['name'], str(exp))
            links[id]['con'] = None
            return

        try:
            # initial ping must be quick
            con.get('ping')
        except HTTPExceptions as exp:
            logger.warning("Connection problem to the %s %s: %s", type, links[id]['name'], str(exp))
            links[id]['con'] = None
            return
        except KeyError as exp:
            logger.warning("The %s '%s' is not initialized: %s", type, links[id]['name'], str(exp))
            links[id]['con'] = None
            return

        logger.info("Connection OK to the %s %s", type, links[id]['name'])


    # Give the links of the passive satellites we can call. For the other ones, only try to
    # connect again.
    def get_connected_passives(self, kind):
        res = []
        for p in self.get_links_from_type(kind).values():
            if not p['passive']:
                continue
            if p.get('con') is None:
                self.pynag_con_init(p['instance_id'], type=kind)
            else:
                res.append(p)
        return res


    # We should push actions to our passives satellites. Not at each turn to the ones that do
    # not take them for now
    def push_actions_to_passives_satellites(self):
        for p in self.get_connected_passives('poller'):
            if time.monotonic() < p.get('refuses_until', 0):
                continue
            lst = self.get_to_run_checks(True, False, p['poller_tags'], worker_name=p['name'])
            self.push_actions(p, 'poller', lst, self.checks)

        for p in self.get_connected_passives('reactionner'):
            if time.monotonic() < p.get('refuses_until', 0):
                continue
            lst = self.get_to_run_checks(False, True, reactionner_tags=p['reactionner_tags'],
                                         worker_name=p['name'], sent=False)
            self.push_actions(p, 'reactionner', lst, self.actions)


    # Send the actions lst, that are copies of the ones in the queue, to the passive satellite p
    def push_actions(self, p, kind, lst, queue):
        if not lst:
            return
        logger.debug("Sending %d actions to the %s %s", len(lst), kind, p['name'])
        refused = False
        try:
            p['con'].post('push_actions', {'actions': lst, 'sched_id': self.instance_id,
                                           'push_flavor': self.push_flavor})
        except (HTTPExceptions, KeyError) as exp:
            if isinstance(exp, HTTPNotReady):
                refused = True
                # Said once: a spare one that waits for the death of the others is not a problem
                if 'refuses_until' not in p:
                    logger.info("The %s %s takes no action for now: it is a spare, it has just "
                                "started, or it stops", kind, p['name'])
                p['refuses_until'] = time.monotonic() + self.PASSIVE_REFUSAL_DELAY
            else:
                logger.warning("Cannot send %d actions to the %s %s: %s", len(lst), kind,
                               p['name'], exp)
                p['con'] = None
            # Nobody has them: without this they would wait for the check of the orphans
            for a in lst:
                if a.id in queue:
                    queue[a.id].status = 'scheduled'
                    queue[a.id].worker = 'none'
        else:
            self.nb_checks_send += len(lst)
            if p.pop('refuses_until', None) is not None:
                logger.info("The %s %s takes our actions now", kind, p['name'])
        # After another failure, nobody knows: it can have the messages
        if not refused:
            for a in lst:
                if a.id in queue:
                    self.remember_told_contacts(queue[a.id])


    def get_actions_from_passives_satellites(self):
        """Fetch the results of the actions run by passive satellites.

        Passive pollers and reactionners do not push their results: the
        scheduler pulls them with ``get_returns``, which answers with a raw
        pickle of the finished actions. They are unpickled with the
        restricted unpickler and queued in ``waiting_results``. A satellite
        that fails does not prevent to look at the other ones.
        """
        for kind in ('poller', 'reactionner'):
            for p in self.get_connected_passives(kind):
                self.get_results_from_passive(p, kind)


    def get_results_from_passive(self, p, kind):
        con = p['con']
        try:
            # Before ask a call that can be long, do a simple ping to be sure it is alive
            con.get('ping')
            # The satellite answers with the raw pickle bytes: give them
            # untouched to the restricted unpickler (converting them
            # to str would corrupt the payload)
            payload = con.get('get_returns', {'sched_id': self.instance_id,
                                              'push_flavor': self.push_flavor}, wait='long')
        except (HTTPExceptions, KeyError) as exp:
            logger.warning("Connection problem to the %s %s: %s", kind, p['name'], exp)
            p['con'] = None
            return

        try:
            results = SafeUnpickler.loads(payload)
            if not isinstance(results, list) or not all(isinstance(r, Action) for r in results):
                raise ValueError("it is not a list of actions")
        except Exception as exp:
            logger.error("Cannot load the passive results of the %s %s: %s", kind, p['name'], exp)
            p['con'] = None
            return

        logger.debug("Received %d passive results from the %s %s", len(results), kind, p['name'])
        self.nb_check_received += len(results)
        for result in results:
            result.set_type_passive()
        with self.waiting_results_lock:
            self.waiting_results.extend(results)


    # Some checks are purely internal, like business based one
    # simply ask their ref to manage it when it's ok to run
    def manage_internal_checks(self):
        now = time.time()
        for c in self.checks.values():
            # must be ok to launch, and not an internal one (business rules based)
            if c.internal and c.status == 'scheduled' and c.is_launchable(now):
                c.ref.manage_internal_check(self.hosts, self.services, c)
                # it manage it, now just ask to consume it
                # like for all checks
                c.status = 'waitconsume'


    # Call by brokers to have broks
    # We give them, and clean them!
    def get_broks(self, bname, broks_batch=0):
        # The queue was too long and some broks were dropped: the last states of some objects
        # may be in them, so send all the states again
        if self.brokers[bname].get('lost_broks', False):
            self.fill_initial_broks(bname)
        res = []
        count = len(self.broks)
        if broks_batch > 0:
            count = min(broks_batch, count)
        res.extend(self.broks[:count])
        del self.broks[:count]
        # If we are here, we are sure the broker entry exists
        count = len(self.brokers[bname]['broks'])
        if broks_batch > 0:
            count = min(max(broks_batch - len(res), 0), count)
        res.extend(self.brokers[bname]['broks'][:count])
        del self.brokers[bname]['broks'][:count]
        return res


    # An element can have its topology changed by an external command
    # if so a brok will be generated with this flag. No need to reset all of
    # them.
    def reset_topology_change_flag(self):
        for i in self.hosts:
            i.topology_change = False
        for i in self.services:
            i.topology_change = False


    # Update the retention file and give all te data in
    # a dict so the read function can pickup what it wants
    # For now compression is not used, but it can be added easily
    # just uncomment :)
    def update_retention_file(self, forced=False):
        # If we set the update to 0, we do not want of this
        # if we do not forced (like at stopping)
        if self.conf.retention_update_interval == 0 and not forced:
            return

        self.hook_point('save_retention')


    # Load the retention file and get status from it. It does not get all checks in progress
    # for the moment, just the status and the notifications.
    def retention_load(self):
        self.hook_point('load_retention')


    # Helper function for module, will give the host, service and contact
    # data
    def get_retention_data(self):
        # We create an all_data dict with list of useful retention data dicts
        # of our hosts, services and contacts. The older versions ignore the contacts and the
        # program.
        all_data = {'hosts': {}, 'services': {}, 'contacts': {}, 'program': {
            prop: value for prop, value in self.get_program_state().items()
            if value != self.configured_program_state[prop]}}
        for h in self.hosts:
            all_data['hosts'][h.host_name] = self.get_object_retention_data(h)
        for s in self.services:
            all_data['services'][(s.host.host_name, s.service_description)] = \
                self.get_object_retention_data(s)
        for c in self.contacts:
            all_data['contacts'][c.contact_name] = self.get_object_retention_data(c)
        return all_data


    # What the external commands can change in the whole program
    program_switches = (
        'enable_notifications', 'execute_host_checks', 'execute_service_checks',
        'accept_passive_host_checks', 'accept_passive_service_checks', 'enable_event_handlers',
        'enable_flap_detection', 'process_performance_data', 'obsess_over_hosts',
        'obsess_over_services', 'check_host_freshness', 'check_service_freshness')
    program_commands = ('global_host_event_handler', 'global_service_event_handler')

    def get_program_state(self):
        state = {prop: getattr(self.conf, prop) for prop in self.program_switches}
        for prop in self.program_commands:
            command = getattr(self.conf, prop, None)
            state[prop] = command.call if command else ''
        return state

    def restore_program_state(self, data):
        """Restore what the external commands changed in the whole program.

        :param dict data: the changed values, by name of the option in ``shinken.cfg``
        """
        # An arbiter of an older version does not send this option
        if not data or not getattr(self.conf, 'use_retained_program_state', True):
            return
        restored = []
        for prop, value in sorted(data.items()):
            if prop in self.program_commands:
                command = CommandCall(self.commands, value) if value else None
                if command and not command.is_valid():
                    logger.warning("The %s '%s' that an external command gave does not exist any "
                                   "more: using the one of the configuration", prop, value)
                    continue
                setattr(self.conf, prop, command)
            elif prop in self.program_switches:
                setattr(self.conf, prop, value)
                value = int(value)
            else:
                continue
            restored.append('%s=%s' % (prop, value))
        if restored:
            logger.warning("The retention keeps what the external commands changed for all the "
                           "hosts and services: %s", ', '.join(restored))
            self.conf.explode_global_conf()
            self.get_and_register_update_program_status_brok()


    # The retention has a property of the configuration, like active_checks_enabled, only if an
    # external command changed it. If not, a change in the configuration would have no effect.
    @staticmethod
    def is_modified_property(o, prop):
        modified_attributes = o.modified_attributes
        if o.my_type == 'contact':
            # host_notifications_enabled is notifications_enabled in modified_host_attributes
            (kind, prop) = prop.split('_', 1)
            modified_attributes = getattr(o, 'modified_%s_attributes' % kind)
        return prop in DICT_MODATTR and DICT_MODATTR[prop].value & modified_attributes != 0


    def get_object_retention_data(self, o):
        """Return the retention data of a host, a service or a contact, by property name."""
        d = {}
        for props in (o.__class__.running_properties, o.__class__.properties):
            for prop, entry in props.items():
                if not entry.retention:
                    continue
                if props is o.__class__.properties and not self.is_modified_property(o, prop):
                    continue
                v = getattr(o, prop)
                # Maybe we should "prepare" the data before saving it
                # like get only names instead of the whole objects
                f = entry.retention_preparation
                if f:
                    v = f(o, v)
                d[prop] = v
        if o.modified_attributes & DICT_MODATTR['custom_variable'].value:
            d['modified_customs'] = o.modified_customs
        return d


    def restore_retention_data(self, data):
        """Restore hosts, services and contacts state from retention data.

        Only the properties flagged ``retention=True`` are restored. Objects
        are not put back "in checking": a new check is scheduled like at a
        normal start (random distributed scheduling).

        Once every object has been restored, ``reprocess_state()`` is called
        on each of them so that derived attributes (scheduled downtime depth,
        acknowledgement flag, problem/impact state) reflect the restored
        downtimes and acknowledgements.

        :param dict data: retention data as built by :meth:`get_retention_data`
        """
        objects = []
        untold = []
        ret_hosts = data.get('hosts', {})
        for ret_h_name in ret_hosts:
            h = self.hosts.find_by_name(ret_h_name)
            if h is not None:
                if self.restore_object_retention_data(h, ret_hosts[ret_h_name]):
                    untold.append(h)
                objects.append(h)

        ret_services = data.get('services', {})
        for (ret_s_h_name, ret_s_desc) in ret_services:
            s = self.services.find_srv_by_name_and_hostname(ret_s_h_name, ret_s_desc)
            if s is not None:
                if self.restore_object_retention_data(
                        s, ret_services[(ret_s_h_name, ret_s_desc)]):
                    untold.append(s)
                objects.append(s)

        # The files of the older versions do not have them
        for (name, contact_data) in data.get('contacts', {}).items():
            c = self.contacts.find_by_name(name)
            if c is not None:
                self.restore_contact_retention_data(c, contact_data)

        self.restore_program_state(data.get('program'))

        # Link again the downtimes with the ones they trigger. The host or service of a
        # triggered downtime may be gone from the configuration.
        for dt in self.downtimes.values():
            dt.activate_me = [self.downtimes[other.id] for other in dt.activate_me
                              if other.id in self.downtimes]

        # Recompute status attributes once all states have been restored
        for o in objects:
            o.reprocess_state()

        # Somebody else may have the place of the contact who left, and with
        # notification_interval 0 no other message would come. Now, or a message restored later
        # could have the same number
        for o in untold:
            o.current_notification_number = 0
            o.create_notifications('PROBLEM')

    def restore_object_retention_data(self, o, data):
        """Restore the retention data of a single host or service.

        Running properties flagged for retention are set back on the
        object, and also the configuration properties if an external
        command had modified them, then linked objects (notifications in
        progress, downtimes, comments, acknowledgement) are re-attached to
        the object and registered in the scheduler. Object id counters are
        raised so that new objects never reuse a restored id.

        :param o: the host or service to restore
        :param dict data: the retention data of this object
        :return: True if nobody will be told of its problem: only a contact who left the
            configuration was about to be
        """
        self.restore_retention_properties(o, self.relink_modified_properties(o, data))
        # The comments below make broks with the whole state: a broker gets them before the
        # initial ones, and Livestatus would forget the acknowledgement for a while
        o.reprocess_ack_and_downtimes_state()
        o.forget_checks_too_far()

        # Re-link the objects loaded from the previous run
        lost_problem = False
        for a in list(o.notifications_in_progress.values()):
            a.ref = o
            if a.contact:
                a.contact = self.contacts.find_by_name(a.contact.get_name())
                if a.contact is None:
                    # He is not in the configuration any more
                    lost_problem = lost_problem or (a.type, a.status) == ('PROBLEM', 'scheduled')
                    del o.notifications_in_progress[a.id]
                    continue
            if self.is_id_of_another(self.actions, a):
                del o.notifications_in_progress[a.id]
                a.id = Action.id
                o.notifications_in_progress[a.id] = a
            self.add(a)
            # Also raise the action id, so ids do not overlap
            a.assume_at_least_id(a.id + 1)
        o.plan_waiting_notifications()
        comments = {c.id: c for c in o.comments}
        for c in o.comments:
            c.ref = o
            if self.is_id_of_another(self.comments, c):
                c.id = new_id(Comment, o)
            self.add(c)
            Comment.id = max(Comment.id, c.id + 1)
        for dt in o.downtimes:
            dt.ref = o
            if self.is_id_of_another(self.downtimes, dt):
                old_id, dt.id = dt.id, new_id(Downtime, o)
                if o.in_maintenance == old_id:
                    o.in_maintenance = dt.id
            # It will be deleted with the downtime
            dt.extra_comment = comments.get(getattr(dt, 'comment_id', None))
            if dt.extra_comment:
                dt.comment_id = dt.extra_comment.id
            Downtime.id = max(Downtime.id, dt.id + 1)
            self.add(dt)
        # The older versions did not save comment_id, and so left the comments of the downtimes
        # that were over
        if all(hasattr(dt, 'comment_id') for dt in o.downtimes):
            used = [dt.extra_comment for dt in o.downtimes]
            for c in o.comments:
                if c.entry_type == 2 and c not in used:
                    c.can_be_deleted = True
        if o.acknowledgement is not None:
            o.acknowledgement.ref = o
            Acknowledge.id = max(Acknowledge.id, o.acknowledgement.id + 1)
        # notified_contacts was saved as a list of contact names: turn it
        # back into a set of contact objects (contacts that are gone are
        # skipped)
        if 'notified_contacts' in data:
            new_notified_contacts = set()
            for cname in o.notified_contacts:
                c = self.contacts.find_by_name(cname)
                if c:
                    new_notified_contacts.add(c)
            o.notified_contacts = new_notified_contacts
        return lost_problem and not o.notified_contacts and not any(
            a.type == 'PROBLEM' for a in o.notifications_in_progress.values())


    # Some hosts come from another scheduler, with its numbers. It can have the same ones as this
    # one for its notifications, and for the comments and downtimes of an older version. Two
    # elements with the same number would hide each other
    @staticmethod
    def is_id_of_another(elements, elt):
        other = elements.get(elt.id)
        return other is not None and other.ref is not elt.ref


    def restore_retention_properties(self, o, data):
        for prop, entry in o.__class__.running_properties.items():
            # The saved data may not contain this property: skip it
            if entry.retention and prop in data:
                setattr(o, prop, data[prop])
        # The older versions saved these ones for each host, even if they were not modified
        for prop, entry in o.__class__.properties.items():
            if entry.retention and prop in data and self.is_modified_property(o, prop):
                if o.my_type != 'contact':
                    o.set_modified(prop)
                setattr(o, prop, data[prop])
        if 'modified_customs' in data and o.my_type != 'contact':
            o.set_modified('custom_variable')
        for (name, value) in data.get('modified_customs', {}).items():
            o.set_custom(name, value)


    def relink_modified_properties(self, o, data):
        """Prepare what the external commands changed in a host or a service.

        Only the names of the periods and of the commands are saved. If a name does not exist
        any more, or if an older version did not save the value, the configuration is used:
        the bit of this property is removed from ``modified_attributes``.

        :param o: the host or service to restore
        :param dict data: the retention data of this object
        :return: a copy of the data, with periods and commands instead of names
        """
        data = dict(data)
        missing = []
        for prop in ('check_period', 'notification_period', 'check_command', 'event_handler',
                     'check_interval', 'retry_interval', 'max_check_attempts',
                     'check_freshness', 'modified_customs'):
            bit = DICT_MODATTR['custom_variable' if prop == 'modified_customs' else prop].value
            if not data.get('modified_attributes', 0) & bit:
                continue
            if prop not in data:
                missing.append(prop)
                data['modified_attributes'] &= ~bit
            elif prop in ('check_period', 'notification_period', 'check_command',
                          'event_handler'):
                name = data[prop]
                data[prop] = self.find_period_or_command(o, prop, name)
                if name and data[prop] is None:
                    logger.warning("The %s '%s' that an external command gave to the %s '%s' "
                                   "does not exist any more: using the one of the configuration",
                                   prop, name, o.my_type, o.get_full_name())
                    del data[prop]
                    data['modified_attributes'] &= ~bit
        if missing:
            logger.warning("What the external commands changed in the %s '%s' is not in the "
                           "retention, written by an older version: using the configuration "
                           "for %s", o.my_type, o.get_full_name(), ', '.join(missing))
        return data


    def find_period_or_command(self, o, prop, name):
        """Return the period or the command of a host or a service, None if it is unknown."""
        if not name:
            return None
        if prop.endswith('_period'):
            return self.timeperiods.find_by_name(name)
        items = self.hosts if o.my_type == 'host' else self.services
        command = items.create_commandcall(o, self.commands, name)
        return command if command.is_valid() else None


    def restore_contact_retention_data(self, c, data):
        """Restore the downtimes of a contact and what the external commands changed.

        :param c: the contact to restore
        :param dict data: the retention data of this contact
        """
        data = dict(data)
        period_props = ('host_notification_period', 'service_notification_period')
        for prop in period_props:
            # Only the name of the period is saved
            if prop in data and self.timeperiods.find_by_name(data[prop]) is None:
                logger.warning("The %s '%s' that an external command gave to the contact '%s' does "
                               "not exist any more: using the one of the configuration",
                               prop, data[prop], c.get_name())
                del data[prop]
                modified = 'modified_%s_attributes' % prop.split('_')[0]
                data[modified] &= ~DICT_MODATTR['notification_period'].value
        self.restore_retention_properties(c, data)
        for prop in period_props:
            if prop in data:
                c.set_notification_period(prop, self.timeperiods.find_by_name(data[prop]))
        for dt in c.downtimes:
            dt.ref = c
            self.add(dt)


    # Fill the self.broks with broks of self (process id, and co)
    # broks of service and hosts (initial status)
    def fill_initial_broks(self, bname, with_logs=False):
        self.brokers[bname]['lost_broks'] = False
        # First a Brok for delete all from my instance_id
        b = Brok('clean_all_my_instance_id', {'instance_id': self.instance_id})
        self.add_Brok(b, bname)

        # first the program status
        b = self.get_program_status_brok()
        self.add_Brok(b, bname)

        #  We can't call initial_status from all this types
        #  The order is important, service need host...
        initial_status_types = (self.timeperiods, self.commands,
                                self.contacts, self.contactgroups,
                                self.hosts, self.hostgroups,
                                self.services, self.servicegroups)

        self.conf.skip_initial_broks = getattr(self.conf, 'skip_initial_broks', False)
        logger.debug("Skipping initial broks? %s", str(self.conf.skip_initial_broks))
        if not self.conf.skip_initial_broks:
            for tab in initial_status_types:
                for i in tab:
                    b = i.get_initial_status_brok()
                    self.add_Brok(b, bname)

        # Only raises the all logs at the scheduler startup
        if with_logs:
            # Ask for INITIAL logs for services and hosts
            for i in self.hosts:
                i.raise_initial_state()
            for i in self.services:
                i.raise_initial_state()

        # Add a brok to say that we finished all initial_pass
        b = Brok('initial_broks_done', {'instance_id': self.instance_id})
        self.add_Brok(b, bname)

        # We now have all full broks
        self.has_full_broks = True

        logger.info("[%s] Created %d initial Broks for broker %s",
                    self.instance_name, len(self.brokers[bname]['broks']), bname)


    # Crate a brok with program status info
    def get_and_register_program_status_brok(self):
        b = self.get_program_status_brok()
        self.add(b)


    # Crate a brok with program status info
    def get_and_register_update_program_status_brok(self):
        b = self.get_program_status_brok()
        b.type = 'update_program_status'
        self.add(b)


    # Get a brok with program status
    # TODO: GET REAL VALUES
    def get_program_status_brok(self):
        now = int(time.time())
        data = {"is_running": 1,
                "instance_id": self.instance_id,
                "instance_name": self.instance_name,
                # 0: an old arbiter did not say it
                "nb_instances": getattr(self.conf, 'nb_instances', 0),
                "last_alive": now,
                "interval_length": self.conf.interval_length,
                "program_start": self.program_start,
                "pid": os.getpid(),
                "daemon_mode": 1,
                "last_command_check": now,
                "last_log_rotation": now,
                "notifications_enabled": self.conf.enable_notifications,
                "active_service_checks_enabled": self.conf.execute_service_checks,
                "passive_service_checks_enabled": self.conf.accept_passive_service_checks,
                "active_host_checks_enabled": self.conf.execute_host_checks,
                "passive_host_checks_enabled": self.conf.accept_passive_host_checks,
                "event_handlers_enabled": self.conf.enable_event_handlers,
                "flap_detection_enabled": self.conf.enable_flap_detection,
                "failure_prediction_enabled": 0,
                "process_performance_data": self.conf.process_performance_data,
                "obsess_over_hosts": self.conf.obsess_over_hosts,
                "obsess_over_services": self.conf.obsess_over_services,
                "modified_host_attributes": 0,
                "modified_service_attributes": 0,
                "global_host_event_handler": self.conf.global_host_event_handler,
                'global_service_event_handler': self.conf.global_service_event_handler,
                'check_external_commands': self.conf.check_external_commands,
                'check_service_freshness': self.conf.check_service_freshness,
                'check_host_freshness': self.conf.check_host_freshness,
                'command_file': self.conf.command_file
                }
        b = Brok('program_status', data)
        return b


    # They are for a configuration that we do not have any more
    def forget_results(self):
        with self.waiting_results_lock:
            self.waiting_results = []


    # Called every 1sec to consume every result in services or hosts
    # with these results, they are OK, CRITICAL, UP/DOWN, etc...
    def consume_results(self):
        # All results are in self.waiting_results
        # We need to get them first
        with self.waiting_results_lock:
            waiting_results = self.waiting_results
            self.waiting_results = []

        for c in waiting_results:
            self.put_results(c)

        # Then we consume them
        # print "**********Consume*********"
        # A service needs the last state of its host
        for c in sorted(self.checks.values(), key=lambda c: c.ref.my_type != 'host'):
            if c.status == 'waitconsume':
                item = c.ref
                item.consume_result(c)
                self.consume_next_passive_results(item)

        # All 'finished' checks (no more dep) raise checks they depends on
        for c in self.checks.values():
            if c.status == 'havetoresolvedep':
                for dependent_checks in c.depend_on_me:
                    # Ok, now dependent will no more wait c
                    dependent_checks.depend_on.remove(c.id)
                # REMOVE OLD DEP CHECK -> zombie
                c.status = 'zombie'

        # Now, reinteger dep checks
        for c in self.checks.values():
            if c.status == 'waitdep' and len(c.depend_on) == 0:
                item = c.ref
                item.consume_result(c)


    def consume_next_passive_results(self, item):
        """Read the other results of an object that received several ones since the last turn."""
        if item.has_unread_passive_result():
            return
        for result in self.next_passive_results.pop(item, []):
            # A planned check was for the first result: if there is one now, it is a forced one
            c = self.external_command.set_passive_result(item, *result, reuse=False)
            if c is not None:
                item.consume_result(c)


    # Called every 1sec to delete all checks in a zombie state
    # zombie = not useful anymore
    def delete_zombie_checks(self):
        # print "**********Delete zombies checks****"
        id_to_del = []
        for c in self.checks.values():
            if c.status == 'zombie':
                id_to_del.append(c.id)
        # une petite tape dans le dos et tu t'en vas, merci...
        # *pat pat* GFTO, thks :)
        for id in id_to_del:
            del self.checks[id]  # ZANKUSEN!


    # Called every 1sec to delete all actions in a zombie state
    # zombie = not useful anymore
    def delete_zombie_actions(self):
        # print "**********Delete zombies actions****"
        id_to_del = []
        for a in self.actions.values():
            if a.status == 'zombie':
                id_to_del.append(a.id)
        # une petite tape dans le dos et tu t'en vas, merci...
        # *pat pat* GFTO, thks :)
        for id in id_to_del:
            del self.actions[id]  # ZANKUSEN!

    def get_maintenance_dt_times(self, now, elt):
        start_time = None
        end_time = None
        period = elt.maintenance_period
        if period is not None and period.is_time_valid(now):
            start_time = period.get_next_valid_time_from_t(now)
            end_time = period.get_next_invalid_time_from_t(start_time + 1) - 1
        elif elt.maintenance_state_id == 1:
            start_time = now
            end_time = elt.get_maintenance_deadline(self.program_start)
        return start_time, end_time

    def update_maintenance_downtimes(self, now):
        # Check maintenance periods
        for elt in self.iter_hosts_and_services():
            elt.check_maintenance_deadline(now, self.program_start)
            if elt.maintenance_period is None and elt.maintenance_state_id == 0 and \
                    elt.in_maintenance is None:
                continue

            if elt.in_maintenance is None:
                start_time, end_time = self.get_maintenance_dt_times(now, elt)

                # Got a maintenance period or check
                if start_time is not None:
                    dt = Downtime(elt, start_time, end_time, True, 0, 0,
                                  "system",
                                  "this downtime was automatically scheduled "
                                  "through a maintenance_period or "
                                  "a maintenance_check")
                    elt.add_downtime(dt)
                    self.add(dt)
                    self.get_and_register_status_brok(elt)
                    elt.in_maintenance = dt.id
            else:
                dt = self.downtimes.get(elt.in_maintenance)
                # In case of retention loading issue, avoid crashing the
                # scheduler if the downtime could not be found
                if dt is None:
                    logger.error(
                        "Failed to find maintenance downtime %s, resetting "
                        "in_maintenance" % elt.in_maintenance
                    )
                    elt.in_maintenance = None
                    continue
                # If detected as under maintenance by check command, the downtime goes
                # on until its deadline, otherwise invalidate it.
                if elt.maintenance_state_id == 1 or \
                        (elt.maintenance_period is not None and
                         elt.maintenance_period.is_time_valid(now)):
                    _, end_time = self.get_maintenance_dt_times(now, elt)
                    dt.end_time = dt.real_end_time = end_time
                    dt.duration = dt.end_time - dt.start_time
                elif elt.maintenance_state_id == 0:
                    dt.end_time = dt.real_end_time = now - 1
                    dt.duration = dt.end_time - dt.start_time

    def cleanup_maintenance_downtimes(self):
        for elt in self.iter_hosts_and_services():
            if elt.in_maintenance is not None and \
                    elt.in_maintenance not in self.downtimes:
                # the main downtimes has expired or was manually deleted
                elt.in_maintenance = None

    # Check for downtimes start and stop, and register
    # them if needed
    def update_downtimes_and_comments(self):
        # Necessary to floor time value because miliseconds may result in
        # too early downtimes expiration.
        now = int(time.time())

        # Look for in objects comments, and look if we already got them
        for elt in self.iter_hosts_and_services():
            for c in elt.comments:
                if c.id not in self.comments:
                    self.comments[c.id] = c

        self.update_maintenance_downtimes(now)

        #  Check the validity of contact downtimes
        for elt in self.contacts:
            for dt in elt.downtimes:
                dt.check_activation()

        # Check start and stop times
        for dt in self.downtimes.values():
            if dt.real_end_time < now:
                # this one has expired
                dt.exit()
            elif now >= dt.start_time and not dt.is_in_effect and not dt.can_be_deleted:
                # A flexible one starts with the problem. For a problem that is already here
                # when its period begins, or when the user adds it, it is now. Not for the
                # state that an impact has from the problem of another object
                if dt.fixed or (dt.trigger_id == 0 and dt.ref.state_type == 'HARD' and
                                dt.ref.get_current_exit_status() != 0):
                    dt.enter()

        # A loop where those downtimes are removed
        # which were marked for deletion (mostly by dt.exit())
        for dt in list(self.downtimes.values()):
            if dt.can_be_deleted is True:
                ref = dt.ref
                self.del_downtime(dt.id)
                self.get_and_register_status_brok(ref)

        # Same for contact downtimes:
        for dt in list(self.contact_downtimes.values()):
            if dt.can_be_deleted is True:
                ref = dt.ref
                self.del_contact_downtime(dt.id)
                self.get_and_register_status_brok(ref)

        # Downtimes are usually accompanied by a comment.
        # An exiting downtime also invalidates it's comment.
        for c in list(self.comments.values()):
            if c.can_be_deleted is True:
                ref = c.ref
                self.del_comment(c.id)
                self.get_and_register_status_brok(ref)

        # If downtimes were previously deleted, cleanup in_maintenance
        self.cleanup_maintenance_downtimes()


    # Main schedule function to make the regular scheduling
    def schedule(self):
        # ask for service and hosts their next check
        for elt in self.iter_hosts_and_services():
            elt.schedule()

    # Main actions reaper function: it get all new checks,
    # notification and event handler from hosts and services
    def get_new_actions(self):
        self.hook_point('get_new_actions')
        # ask for service and hosts their next check
        for elt in self.iter_hosts_and_services():
            for a in elt.actions:
                self.add(a)
            # We take all, we can clear it
            elt.actions = []


    # Similar as above, but for broks
    def get_new_broks(self):
        # ask for service and hosts their broks waiting
        # be eaten
        for elt in self.iter_hosts_and_services():
            self.add_waiting_broks(elt)


    # Raises checks for no fresh states for services and hosts
    def check_freshness(self):
        # print "********** Check freshness******"
        now = time.time()
        for elt in self.iter_hosts_and_services():
            # Nothing was ever received: it is not late now, but freshness_threshold after the
            # first time that we saw it, like in Nagios. The retention keeps this date.
            if elt.check_freshness and not elt.active_checks_enabled and \
                    not elt.last_state_update:
                elt.last_state_update = now
            c = elt.do_check_freshness()
            if c is not None:
                self.add(c)


    # Check for orphaned checks: checks that never returns back
    # so if inpoller and t_to_go < now - 300s: pb!
    # Warn only one time for each "worker"
    # XXX I think we should make "time_to_orphanage" configurable
    #     each action type, each for notification, event_handler & check
    #     I think it will be a little more useful that way, not sure tho
    def check_orphaned(self):
        # NB: look at the time they were taken, not at the time they were planned: after an
        # outage of the satellites they can be taken very late
        worker_names = {}
        now = int(time.time())
        for c in self.checks.values():
            time_to_orphanage = c.ref.get_time_to_orphanage()
            if time_to_orphanage:
                polled_at = getattr(c, 'polled_at', c.t_to_go)
                if c.status == 'inpoller' and polled_at < now - time_to_orphanage:
                    c.status = 'scheduled'
                    if c.worker not in worker_names:
                        worker_names[c.worker] = {"checks": 1}
                        continue
                    if "checks" not in worker_names[c.worker]:
                        worker_names[c.worker]["checks"] = 1
                        continue
                    worker_names[c.worker]["checks"] += 1
        for a in self.actions.values():
            time_to_orphanage = a.ref.get_time_to_orphanage()
            # With 0, a lost check is only replaced by the next one. Nothing replaces an alert
            if a.is_a == 'notification':
                time_to_orphanage = time_to_orphanage or LOST_NOTIFICATION_DELAY
            if time_to_orphanage:
                polled_at = getattr(a, 'polled_at', a.t_to_go)
                if a.status == 'inpoller' and polled_at < now - time_to_orphanage:
                    a.status = 'scheduled'
                    if a.worker not in worker_names:
                        worker_names[a.worker] = {"actions": 1}
                        continue
                    if "actions" not in worker_names[a.worker]:
                        worker_names[a.worker]["actions"] = 1
                        continue
                    worker_names[a.worker]["actions"] += 1

        reenabled = {"checks": 0, "actions": 0}
        for w in worker_names:
            for _type in worker_names[w]:
                reenabled[_type] += worker_names[w][_type]
                logger.warning("%d %s never came back for the satellite "
                               "'%s'. I reenable them for polling",
                               worker_names[w][_type], _type, w)
        for _type in reenabled:
            count = reenabled[_type]
            if count:
                statsmgr.incr("scheduler.%s.reenabled" % _type, count, "queue")


    # Each loop we are going to send our broks to our modules (if need)
    def send_broks_to_modules(self):
        t0 = time.time()
        nb_sent = 0
        for mod in self.sched_daemon.modules_manager.get_external_instances():
            logger.debug("Look for sending to module %s", mod.get_name())
            q = mod.to_q
            to_send = [b for b in self.broks
                       if not getattr(b, 'sent_to_sched_externals', False) and mod.want_brok(b)]
            q.put(to_send)
            nb_sent += len(to_send)

        # No more need to send them
        for b in self.broks:
            b.sent_to_sched_externals = True
        logger.debug("Time to send %s broks (after %d secs)", nb_sent, time.time() - t0)


    # special one for scheduler ; see Daemon.get_objects_from_from_queues()
    def get_objects_from_from_queues(self):
        ''' Same behavior than Daemon.get_objects_from_from_queues(). '''
        return self.sched_daemon.get_objects_from_from_queues()


    # Gets internal metrics for both statsd and
    def get_internal_metrics(self):
        # Queues
        metrics = [
            ('core.scheduler.mem', get_memory(), 'system'),
            ('core.scheduler.checks.queue', len(self.checks), 'queue'),
            ('core.scheduler.actions.queue', len(self.actions), 'queue'),
            ('core.scheduler.broks.queue', len(self.broks), 'queue'),
            ('core.scheduler.downtimes.queue', len(self.downtimes), 'queue'),
            ('core.scheduler.comments.queue', len(self.comments), 'queue'),
        ]

        # Queues. The statsd thread is here while the main one changes the checks:
        # only the copy is done in one go
        states = Counter([c.status for c in list(self.checks.values())])
        for s in ("scheduled", "inpoller", "zombie", "timeout",
                  "waitconsume", "waitdep", "havetoresolvedep"):
            metrics.append(('core.scheduler.checks.%s' % s, states[s], 'queue'))

        # Latency
        latencies = [s.latency for s in self.services]
        lat_avg, lat_min, lat_max = nighty_five_percent(latencies)
        if lat_min is not None:
            metrics.append(('core.scheduler.latency.min', lat_min, 'queue'))
            metrics.append(('core.scheduler.latency.avg', lat_avg, 'queue'))
            metrics.append(('core.scheduler.latency.max', lat_max, 'queue'))

        # Objects
        for t in ("contacts", "contactgroups", "hosts", "hostgroups",
                  "services", "servicegroups", "commands"):
            count = len(getattr(self, t))
            metrics.append(('core.scheduler.%s' % t, count, 'object'))

        return metrics


    # Main structure for stats, given over HTTP
    def get_stats_struct(self):
        now = int(time.time())

        res = self.sched_daemon.get_stats_struct()
        instance_name = getattr(self, "instance_name", "")
        res.update({'name': instance_name, 'type': 'scheduler'})
        # Without a configuration (spare scheduler) there is nothing else to say
        if not hasattr(self, 'services'):
            return res

        # Get a overview of the latencies with just
        # a 95 percentile view, but lso min/max values
        latencies = [s.latency for s in self.services]
        lat_avg, lat_min, lat_max = nighty_five_percent(latencies)
        res['latency'] = {'avg': lat_avg or 0.0, 'min': lat_min or 0.0, 'max': lat_max or 0.0}

        # Managed objects
        res["objects"] = {}
        for t in ("contacts", "contactgroups", "hosts", "hostgroups",
                  "services", "servicegroups", "commands"):
            res["objects"][t] = len(getattr(self, t))

        # metrics specific
        metrics = res['metrics']
        for metric in self.get_internal_metrics():
            name, value, mtype = metric
            metrics.append((name, value, now, mtype))

        all_commands = {}
        # compute some stats
        for elt in self.iter_hosts_and_services():
            last_cmd = elt.last_check_command
            if not last_cmd:
                continue
            interval = elt.check_interval
            if interval == 0:
                interval = 1
            cmd = os.path.split(last_cmd.split(' ', 1)[0])[1]
            u_time = elt.u_time
            s_time = elt.s_time
            old_u_time, old_s_time = all_commands.get(cmd, (0.0, 0.0))
            old_u_time += u_time / interval
            old_s_time += s_time / interval
            all_commands[cmd] = (old_u_time, old_s_time)
        # now sort it
        p = []
        for (c, e) in all_commands.items():
            u_time, s_time = e
            p.append({'cmd': c, 'u_time': u_time, 's_time': s_time})
        p.sort(key=lambda e: e['u_time'], reverse=True)
        # Only the 10 that take the most CPU time
        res['commands'] = p[:10]
        return res


    # Main function
    def run(self):
        # Then we see if we've got info in the retention file
        self.retention_load()

        # Finally start the external modules now we got our data
        self.hook_point('pre_scheduler_mod_start')
        self.sched_daemon.modules_manager.start_external_instances(late_start=True)

        # Ok, now all is initialized, we can make the initial broks
        logger.info("[%s] First scheduling launched", self.instance_name)
        self.schedule()
        logger.info("[%s] First scheduling done", self.instance_name)

        # Now connect to the passive satellites if needed
        for p_id in self.pollers:
            self.pynag_con_init(p_id, type='poller')

        for r_id in self.reactionners:
            self.pynag_con_init(r_id, type='reactionner')

        # Ticks are for recurrent function call like consume
        # del zombies etc
        ticks = 0
        timeout = 1.0  # For the select
        # The schedulers start together, but they may have the same retention file, where each
        # one waits for the others: share the time between their saves
        shifts = {'update_retention_file': self.conf.retention_update_interval * 60 *
                  self.instance_id // getattr(self.conf, 'nb_instances', 1)}

        gogogo = time.monotonic()

        # We must reset it if we received a new conf from the Arbiter.
        # Otherwise, the stat check average won't be correct
        self.nb_check_received = 0

        self.load_one_min = Load(initial_value=1)
        logger.debug("First loop at %d", time.time())
        while self.must_run:
            # print "Loop"
            # Before answer to brokers, we send our broks to modules
            # Ok, go to send our broks to our external modules
            # self.send_broks_to_modules()

            elapsed, _, _ = self.sched_daemon.handleRequests(timeout)
            if elapsed:
                timeout -= elapsed
                if timeout > 0:
                    continue

            self.load_one_min.update_load(self.sched_daemon.sleep_time)

            # load of the scheduler is the percert of time it is waiting
            l = min(100, 100.0 - self.load_one_min.get_load() * 100)
            logger.debug("Load: (sleep) %.2f (average: %.2f) -> %d%%",
                         self.sched_daemon.sleep_time, self.load_one_min.get_load(), l)

            self.sched_daemon.sleep_time = 0.0

            # Timeout or time over
            timeout = 1.0
            ticks += 1

            # Do recurrent works like schedule, consume
            # delete_zombie_checks
            for i in self.recurrent_works:
                (name, f, nb_ticks) = self.recurrent_works[i]
                # A 0 in the tick will just disable it
                if nb_ticks != 0:
                    if (ticks + shifts.get(name, 0)) % nb_ticks == 0:
                        # Call it and save the time spend in it
                        _t = time.time()
                        f()
                        statsmgr.timing('loop.scheduler.%s' % name, time.time() - _t, 'perf')
                # Getting memory has a cost, do not cellect it if not needed

            # DBG: push actions to passives?
            self.push_actions_to_passives_satellites()
            self.get_actions_from_passives_satellites()

            # stats
            nb_scheduled = len([c for c in self.checks.values() if c.status == 'scheduled'])
            nb_inpoller = len([c for c in self.checks.values() if c.status == 'inpoller'])
            nb_zombies = len([c for c in self.checks.values() if c.status == 'zombie'])
            nb_notifications = len(self.actions)

            logger.debug("Checks: total %s, scheduled %s,"
                         "inpoller %s, zombies %s, notifications %s",
                         len(self.checks), nb_scheduled, nb_inpoller, nb_zombies, nb_notifications)

            # Get a overview of the latencies with just
            # a 95 percentile view, but lso min/max values
            latencies = [s.latency for s in self.services]
            lat_avg, lat_min, lat_max = nighty_five_percent(latencies)
            if lat_avg is not None:
                logger.debug("Latency (avg/min/max): %.2f/%.2f/%.2f", lat_avg, lat_min, lat_max)

            # print "Notifications:", nb_notifications
            now = time.monotonic()

            if self.nb_checks_send != 0:
                logger.debug("Nb checks/notifications/event send: %s", self.nb_checks_send)
            self.nb_checks_send = 0
            if self.nb_broks_send != 0:
                logger.debug("Nb Broks send: %s", self.nb_broks_send)
            self.nb_broks_send = 0

            time_elapsed = now - gogogo
            logger.debug("Check average = %d checks/s", int(self.nb_check_received / time_elapsed))

            if self.need_dump_memory:
                self.sched_daemon.dump_memory()
                self.need_dump_memory = False

            if self.need_objects_dump:
                logger.debug('I need to dump my objects!')
                self.dump_objects()
                self.dump_config()
                self.need_objects_dump = False

            # Checks if memory consumption did not exceed allowed thresold
            self.sched_daemon.check_memory_usage()

        # What we save must hold the results of the last second: nobody sends a passive one
        # again, and without its result a notification is sent a second time
        self.get_new_actions()
        self.consume_results()

        # WE must save the retention at the quit BY OURSELF
        # because our daemon will not be able to do it for us
        self.update_retention_file(True)
