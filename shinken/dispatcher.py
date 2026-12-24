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

"""
 This is the class of the dispatcher. Its role is to dispatch
 configurations to other elements like schedulers, reactionner,
 pollers, receivers and brokers. It is responsible for high availability part. If an
 element dies and the element type has a spare, it sends the config of the
 dead one to the spare
"""

import time
import random
import zlib

from shinken.util import alive_then_spare_then_deads, my_sort
from shinken.log import logger

# Always initialize random :)
random.seed()


# Dispatcher Class
class Dispatcher:

    # Seconds before the same attempt is done again: maybe a daemon refused its
    # configuration for a reason that we do not see
    RETRY_INTERVAL = 5
    # Seconds given at each turn to the pings of the daemons, if some do not answer
    MAX_CHECK_TIME = 3
    # Seconds given to a scheduler to save its retention, when another one gets its
    # configuration
    MAX_RELEASE_TIME = 5
    # Seconds given to the daemons that start at the same time as us to open their port
    MAX_START_TIME = 10
    # The id of a configuration is only its position among the ones of all the realms: it
    # changes when a scheduler is added or removed, even in another realm. So its flavor also
    # tells for which scheduler it was made, above the bits of the random number: the daemons
    # only give the flavor back
    MARK_POSITION = 32

    # Load all elements, set them as not assigned
    # and add them to elements, so loop will be easier :)
    def __init__(self, conf, arbiter):
        self.arbiter = arbiter
        # Pointer to the whole conf
        self.conf = conf
        self.realms = conf.realms
        # Direct pointer to important elements for us

        for sat_type in ('arbiters', 'schedulers', 'reactionners',
                         'brokers', 'receivers', 'pollers'):
            setattr(self, sat_type, getattr(self.conf, sat_type))

            # for each satellite, we look if current arbiter have a specific
            # satellitemap value set for this satellite.
            # if so, we give this map to the satellite (used to build satellite URI later)
            if arbiter is None:
                continue

            key = sat_type[:-1] + '_name'  # i.e: schedulers -> scheduler_name
            for satellite in getattr(self, sat_type):
                sat_name = getattr(satellite, key)
                satellite.set_arbiter_satellitemap(arbiter.satellitemap.get(sat_name, {}))

        self.dispatch_queue = {'schedulers': [], 'reactionners': [],
                               'brokers': [], 'pollers': [], 'receivers': []}
        self.elements = []  # all elements, sched and satellites
        self.satellites = []  # only satellites not schedulers

        for cfg in self.conf.confs.values():
            cfg.is_assigned = False
            cfg.assigned_to = None
            # We try to remember each "push", so we
            # can know with configuration ids+flavor
            # if a satellite already got it or not :)
            cfg.push_flavor = 0
            # The master arbiter that gave it to us, a spare one, can have an older version
            if not hasattr(cfg, 'external_commands'):
                cfg.external_commands = []
                cfg.commands_batch = None

        # Configuration id -> the scheduler that it was made for: its weight, its retention
        self.nominal_schedulers = {}
        # Configuration id -> all the schedulers that can take it
        self.possible_schedulers = {}
        for r in self.realms:
            self.nominal_schedulers.update(zip(sorted(r.confs), r.get_nominal_schedulers()))
            self.possible_schedulers.update(
                dict.fromkeys(r.confs, self.get_scheduler_ordered_list(r)))
        # Configuration id -> what tells for which scheduler it was made, see MARK_POSITION
        self.marks = {cfg_id: zlib.crc32(sched.get_name().encode('utf-8')) or 1
                      for cfg_id, sched in self.nominal_schedulers.items()}

        # Add satellites in the good lists
        self.elements.extend(self.schedulers)

        # Others are in 2 lists
        self.elements.extend(self.reactionners)
        self.satellites.extend(self.reactionners)
        self.elements.extend(self.pollers)
        self.satellites.extend(self.pollers)
        self.elements.extend(self.brokers)
        self.satellites.extend(self.brokers)
        self.elements.extend(self.receivers)
        self.satellites.extend(self.receivers)

        # Some flag about dispatch need or not
        self.dispatch_ok = False
        self.first_dispatch_done = False
        self.end_of_starts = time.monotonic() + self.MAX_START_TIME
        # The last attempt that did not solve everything: its time and what it
        # depended on
        self.last_attempt = None
        # Subject -> what we said about it, see log_change
        self.last_logs = {}
        # Rank of the next element to check, see check_alive
        self.next_check = 0
        # All the flavors that we gave, and whether a scheduler that took one now has one
        # that comes from someone else
        self.my_flavors = set()
        self.another_arbiter_leads = False

        # Prepare the satellites confs
        for satellite in self.satellites:
            satellite.prepare_for_conf()

        # Some properties must be given to satellites from global
        # configuration, like the max_plugins_output_length to pollers
        parameters = {'max_plugins_output_length': self.conf.max_plugins_output_length}
        for poller in self.pollers:
            poller.add_global_conf_parameters(parameters)

        # Reset need_conf for all schedulers.
        # A spare arbiter can take the lead a second time, with the same configuration:
        # forget what we gave the first time, and ask who has what
        for s in self.schedulers:
            s.need_conf = True
            s.conf = None
            s.push_flavor = 0
        for elt in self.elements:
            elt.last_check = 0
        # Same for receivers
        for rec in self.receivers:
            rec.need_conf = True


    # A problem is found again at each turn: log it when it appears or changes
    def log_change(self, log, subject, message, *args):
        text = message % args
        if self.last_logs.get(subject) != text:
            self.last_logs[subject] = text
            log(text)


    # Log the end of a problem, if there was one
    def log_end(self, subject, message, *args):
        if self.last_logs.pop(subject, None) is not None:
            logger.info(message, *args)


    # checks alive elements
    def check_alive(self):
        # Each one in turn: we go on after the last one of the previous turn. If we came
        # back to the first one, some silent daemons, a machine that is lost for example,
        # would take all the time, and the last ones would never be checked
        end = time.monotonic() + self.MAX_CHECK_TIME
        for _ in self.elements:
            if time.monotonic() >= end:
                break
            elt = self.elements[self.next_check % len(self.elements)]
            self.next_check += 1
            elt.update_infos()

        for elt in self.elements:
            # Not alive needs new need_conf
            # and spare too if they do not have already a conf
            # REF: doc/shinken-scheduler-lost.png (1)
            if not elt.alive or hasattr(elt, 'conf') and elt.conf is None:
                elt.need_conf = True

        for arb in self.arbiters:
            # If not me, but not the master too
            if arb != self.arbiter and arb.spare:
                arb.update_infos()
                # No table of a broker shows the arbiters: nobody will take these broks
                arb.broks = []


    # A configuration stays where it already runs, so nothing can move before each
    # scheduler was asked, once at least: the silent ones make us wait some turns.
    # When a machine boots, a daemon can open its port after our start. Another one, a spare
    # one for example, would keep its work, so wait for it, some turns only: it is soon dead,
    # except if another machine is silent, which makes the turns long
    def are_daemons_known(self):
        if not all(sched.last_check != 0 for sched in self.schedulers):
            return False
        return (self.first_dispatch_done or time.monotonic() > self.end_of_starts
                or not any(elt.alive and elt.nobody_there for elt in self.elements))


    # Each configuration has a scheduler, or one that can take it, that answered its last test.
    # Without one, only the other arbiter can give it, if it reaches more machines than us. This
    # is asked by the thread of a request, maybe during a long /put_conf to this scheduler. A
    # realm without hosts has a configuration too, but nobody needs it
    def can_give_all_confs(self):
        return all(any(sched.attempt == 0 and (sched.conf is None or sched.conf is cfg)
                       for sched in self.possible_schedulers[cfg.id])
                   for r in self.realms for cfg in r.confs.values() if cfg.hosts)


    # Check if all active items are still alive
    # the result goes into self.dispatch_ok
    # TODO: finish need conf
    def check_dispatch(self):
        # Check if the other arbiter has a conf, but only if I am a master
        for arb in self.arbiters:
            # If not me and I'm a master
            if arb != self.arbiter and self.arbiter and not self.arbiter.spare:
                if not arb.is_available():
                    continue
                # A connection that is open goes on after a new rule of a firewall, or without the
                # DNS. The spare arbiter would hear us, and never lead, although we can not reach
                # its machine any more: only a new connection tells
                if not self.can_give_all_confs():
                    arb.con = None
                have_conf = arb.have_conf(self.conf.magic_hash)
                if have_conf is None:
                    # It did not answer, it is not the time to give it something
                    continue
                if not have_conf:
                    if not hasattr(self.conf, 'whole_conf_pack'):
                        logger.error('CRITICAL: the arbiter try to send a configureion but '
                                     'it is not a MASTER one?? Look at your configuration.')
                        continue
                    if not arb.put_conf(self.conf.whole_conf_pack):
                        continue
                # Remind it that WE are the master here, and still alive!
                arb.do_not_run()

        # We check for confs to be dispatched on alive scheds. If not dispatched, need dispatch :)
        # and if dispatch on a failed node, remove the association, and need a new dispatch
        for r in self.realms:
            for cfg_id in r.confs:
                push_flavor = r.confs[cfg_id].push_flavor
                sched = r.confs[cfg_id].assigned_to
                if sched is None:
                    if self.first_dispatch_done:
                        self.log_change(logger.warning, ('unmanaged', cfg_id),
                                        "Scheduler configuration %d is unmanaged!!", cfg_id)
                    self.dispatch_ok = False
                else:
                    if not sched.alive:
                        self.dispatch_ok = False  # so we ask a new dispatching
                        logger.warning("Scheduler %s had the configuration %d but is dead, "
                                       "I am not happy.", sched.get_name(), cfg_id)
                        self.unassign(sched)
                    # Maybe the scheduler restarts, so is alive but without
                    # the conf we think it was managing so ask it what it is
                    # really managing, and if not, put the conf unassigned.
                    # But if it does not answer, we do not know: it will soon
                    # be dead, or it is only busy
                    elif sched.reachable and not sched.do_i_manage(cfg_id, push_flavor):
                        self.dispatch_ok = False  # so we ask a new dispatching
                        logger.warning("Scheduler %s did not managed its configuration %d, "
                                       "I am not happy.", sched.get_name(), cfg_id)
                        # Not a restart: it took ours, then this one
                        if sched.managed_confs.get(cfg_id, push_flavor) not in self.my_flavors:
                            self.another_arbiter_leads = True
                            self.log_change(
                                logger.error, 'another arbiter',
                                "Another arbiter gives configurations too, to %s for example: "
                                "it can not reach me, or I can not reach it. Check the network "
                                "between the arbiters, and their addresses", sched.get_name())
                        self.unassign(sched)
                        sched.need_conf = True
                    # Else: ok the conf is managed by a living scheduler

        # Maybe satellites are alive, but do not have a cfg yet.
        # I think so. It is not good. I ask a global redispatch for
        # the cfg_id I think is not correctly dispatched.
        for r in self.realms:
            for cfg_id in r.confs:
                push_flavor = r.confs[cfg_id].push_flavor
                try:
                    for kind in ('reactionner', 'poller', 'broker', 'receiver'):
                        # We must have the good number of satellite or we are not happy
                        # So we are sure to raise a dispatch every loop a satellite is missing
                        missing = (r.get_nb_of_must_have_satellites(kind)
                                   - len(r.to_satellites_managed_by[kind][cfg_id]))
                        subject = ('missing', r.get_name(), kind, cfg_id)
                        if missing <= 0:
                            self.log_end(subject, "[%s] Enough satellites %s for configuration %d",
                                         r.get_name(), kind, cfg_id)
                        else:
                            self.log_change(logger.warning, subject,
                                            "[%s] Missing satellite %s for configuration %d: %d",
                                            r.get_name(), kind, cfg_id, missing)

                            # TODO: less violent! Must only resent to who need?
                            # must be caught by satellite who sees that
                            # it already has the conf (hash) and do nothing
                            self.dispatch_ok = False  # so we will redispatch all
                            r.to_satellites_need_dispatch[kind][cfg_id] = True
                        for satellite in list(r.to_satellites_managed_by[kind][cfg_id]):
                            # Maybe the sat was marked as not alive, but still in
                            # to_satellites_managed_by. That means that a new dispatch
                            # is needed
                            # Or maybe it is alive but I thought that this reactionner
                            # managed the conf and it doesn't.
                            # I ask a full redispatch of these cfg for both cases

                            if push_flavor == 0 and satellite.alive:
                                logger.warning('[%s] The %s %s manage a unmanaged configuration',
                                               r.get_name(), kind, satellite.get_name())
                                continue
                            if not satellite.alive or (
                                    satellite.reachable
                                    and not satellite.do_i_manage(cfg_id, push_flavor)):
                                logger.warning('[%s] The %s %s seems to be down, '
                                               'I must re-dispatch its role to someone else.',
                                               r.get_name(), kind, satellite.get_name())
                                self.dispatch_ok = False  # so we will redispatch all
                                r.to_satellites_need_dispatch[kind][cfg_id] = True
                                # The others keep their job until the dispatch
                                r.to_satellites_managed_by[kind][cfg_id].remove(satellite)
                # At the first pass, there is no cfg_id in to_satellites_managed_by
                except KeyError:
                    pass

        # Look for receivers. If they got conf, it's ok, if not, need a simple
        # conf
        for r in self.realms:
            for rec in r.receivers:
                # If the receiver does not have a conf, must got one :)
                if rec.reachable and rec.is_available() and rec.got_conf() is False:
                    self.dispatch_ok = False  # so we will redispatch all
                    rec.need_conf = True


    # The receivers must know the hosts of the configurations that they manage. To be done at
    # each turn: they forget them when they restart, and a request can fail
    def push_host_names(self):
        for r in self.realms:
            for cfg in r.confs.values():
                for rec in r.to_satellites_managed_by['receiver'].get(cfg.id, []):
                    if cfg.id in rec.known_host_names or not rec.reachable \
                            or not rec.is_available():
                        continue
                    hnames = [h.get_name() for h in cfg.hosts]
                    logger.debug("[%s] Sending %s hostnames to the receiver %s",
                                 r.get_name(), len(hnames), rec.get_name())
                    rec.push_host_names(cfg.id, hnames)


    # This scheduler does not manage its configuration any more: it is to be
    # given to another one, with the external commands that it did not take
    def unassign(self, sched):
        conf = sched.conf
        if conf is not None:
            conf.assigned_to = None
            conf.is_assigned = False
            conf.push_flavor = 0
            self.move_external_commands(sched, conf)
        sched.push_flavor = 0
        sched.conf = None


    @staticmethod
    def move_external_commands(source, target):
        target.external_commands = source.external_commands
        target.commands_batch = source.commands_batch
        source.external_commands = []
        source.commands_batch = None


    # We stop before a configuration was given: the master arbiter has just spoken, for example.
    # The scheduler that already runs it can take its external commands
    def assign_running_confs(self):
        for cfg in [cfg for r in self.realms for cfg in r.confs.values() if not cfg.is_assigned]:
            for sched in self.schedulers:
                if sched.conf is None and self.runs(sched, cfg):
                    sched.conf = cfg
                    cfg.is_assigned = True
                    cfg.assigned_to = sched
                    self.move_external_commands(cfg, sched)
                    break


    # Imagine a world where... oh no, wait...
    # Imagine a master got the conf and the network is down
    # a spare takes it (good :) ). Like the Empire, the master
    # strikes back! It was still alive! (like Elvis). It still got conf
    # and is running! not good!
    # Bad dispatch: a link that has a conf but I do not allow this
    # so I ask it to wait a new conf and stop kidding.
    def check_bad_dispatch(self):
        if not self.are_daemons_known():
            return

        for elt in self.elements:
            if hasattr(elt, 'conf'):
                # If element has a conf, I do not care, it's a good dispatch
                # If dead: I do not ask it something, it won't respond..
                if elt.conf is None and elt.reachable and elt.is_available():
                    # print "Ask", elt.get_name() , 'if it got conf'
                    if elt.have_conf():
                        logger.warning("The element %s have a conf and should "
                                       "not have one! I ask it to idle now",
                                       elt.get_name())
                        elt.active = False
                        elt.wait_new_conf()
                        # I do not care about order not send or not. If not,
                        # The next loop will resent it
                    # else:
                    #    print "No conf"

        # I ask satellites which sched_id they manage. If I do not agree, I ask
        # them to remove it
        for satellite in self.satellites:
            kind = satellite.get_my_type()
            if satellite.reachable and satellite.is_available():
                cfg_ids = satellite.managed_confs  # what_i_managed()
                # I do not care about satellites that do nothing, they already
                # do what I want :)
                if len(cfg_ids) != 0:
                    id_to_delete = []
                    without_scheduler = []
                    for cfg_id in cfg_ids:
                        # DBG print kind, ":", satellite.get_name(), "manage cfg id:", cfg_id
                        # Maybe its scheduler was removed from the configuration of Shinken
                        if not any(cfg_id in r.confs for r in self.realms):
                            id_to_delete.append(cfg_id)
                        # Ok, we search for realms that have the conf
                        for r in self.realms:
                            if cfg_id in r.confs:
                                # Ok we've got the realm, we check its to_satellites_managed_by
                                # to see if reactionner is in. If not, we remove he sched_id for it
                                if satellite not in r.to_satellites_managed_by[kind][cfg_id]:
                                    # No scheduler can run it now: the broker must go on
                                    # showing its objects
                                    if kind == 'broker' and not r.confs[cfg_id].is_assigned:
                                        without_scheduler.append(cfg_id)
                                    else:
                                        id_to_delete.append(cfg_id)
                    # It must not get them again with its next configuration
                    for cfg_id in id_to_delete + without_scheduler:
                        satellite.cfg['schedulers'].pop(cfg_id, None)
                    for cfg_id in without_scheduler:
                        # 0 is not a real flavor: the broker already knows
                        if cfg_ids[cfg_id] != 0 and satellite.scheduler_is_down(cfg_id):
                            logger.info("The configuration N%d has no scheduler: %s keeps the "
                                        "last state of its objects", cfg_id, satellite.get_name())
                            cfg_ids[cfg_id] = 0
                    # Maybe we removed all cfg_id of this reactionner
                    # We can put it idle, no active and wait_new_conf
                    if len(id_to_delete) == len(cfg_ids):
                        satellite.active = False
                        logger.info("I ask %s to wait a new conf", satellite.get_name())
                        if satellite.wait_new_conf():
                            satellite.managed_confs = {}
                    else:
                        # It is not fully idle, just less cfg
                        for id in id_to_delete:
                            logger.info("I ask to remove configuration N%d from %s",
                                        id, satellite.get_name())
                            if satellite.remove_from_conf(id):
                                satellite.managed_confs.pop(id, None)


    # Make an ORDERED list of schedulers so we can
    # send them conf in this order for a specific realm
    def get_scheduler_ordered_list(self, r):
        # get scheds, alive and no spare first
        scheds = []
        for s in r.schedulers:
            scheds.append(s)

        # now the spare scheds of higher realms
        # they are after the sched of realm, so
        # they will be used after the spare of
        # the realm
        for higher_r in r.higher_realms:
            for s in higher_r.schedulers:
                if s.spare:
                    scheds.append(s)

        # Now we sort the scheds so we take master, then spare
        # the dead, but we do not care about them
        scheds = my_sort(scheds, alive_then_spare_then_deads)
        scheds.reverse()  # pop is last, I need first

        print_sched = [s.get_name() for s in scheds]
        print_sched.reverse()

        return scheds


    # This scheduler runs this configuration, maybe with another id. An arbiter of an older
    # version gave no mark: then we only have the id
    def runs(self, sched, conf):
        for cfg_id, flavor in sched.managed_confs.items():
            mark = flavor >> self.MARK_POSITION
            if mark == self.marks[conf.id] or (mark == 0 and cfg_id == conf.id):
                return True
        return False


    # Without a mark, a configuration that has not the size for the weight of its scheduler is
    # another one: a scheduler was added, and the ids changed
    def can_keep(self, sched, conf):
        marked = any(flavor >> self.MARK_POSITION for flavor in sched.managed_confs.values())
        return (self.runs(sched, conf) and sched in self.possible_schedulers[conf.id]
                and (marked or sched.spare
                     or sched.weight == self.nominal_schedulers[conf.id].weight))


    # The schedulers of a realm for one configuration, the best one is the last. When
    # the arbiter starts, or when the spare one takes the lead, they already run: a
    # configuration stays where it is, for the states and the retention. But the
    # master arbiter comes back to the nominal schedulers if they are alive again
    def sort_schedulers_for_conf(self, scheds, conf):
        keep_spares = self.arbiter is not None and self.arbiter.spare
        scheds.sort(key=lambda s: (keep_spares or not s.spare, self.can_keep(s, conf),
                                   s is self.nominal_schedulers[conf.id],
                                   not s.managed_confs))


    # Another configuration is still to be given to this scheduler: the one that it runs, or if
    # there is none, the one that was made for it, if nobody runs it. If it took this one, the
    # hosts of the other one would not be checked any more, and their states would stay in its
    # retention: the scheduler of this one is maybe only down, or silent for a moment
    def must_keep_its_conf(self, sched, conf):
        to_give = [cfg for r in self.realms for cfg in r.confs.values() if not cfg.is_assigned]
        own = ([cfg for cfg in to_give if self.can_keep(sched, cfg)]
               or [cfg for cfg in to_give if self.nominal_schedulers[cfg.id] is sched
                   and not any(self.can_keep(s, cfg) for s in self.schedulers)])
        return bool(own) and conf not in own


    # The order in which the configurations look for a scheduler: first the ones whose own
    # scheduler is there, then the ones that nobody runs
    def sort_confs_to_dispatch(self, confs):
        confs.sort(key=lambda conf: (
            not self.nominal_schedulers[conf.id].is_available(),
            any(self.can_keep(s, conf) for s in self.schedulers)))


    # Another scheduler runs this configuration, like a spare that is not needed any
    # more: ask it to stop first. It saves its retention, that the new one may load
    def release_conf(self, conf, new_sched):
        for sched in self.schedulers:
            if (sched is new_sched or sched.conf is not None or not sched.reachable
                    or not sched.is_available() or not self.runs(sched, conf)):
                continue
            logger.info("The scheduler %s gives the configuration %d to %s",
                        sched.get_name(), conf.id, new_sched.get_name())
            sched.wait_new_conf()
            end = time.monotonic() + self.MAX_RELEASE_TIME
            while (self.runs(sched, conf) and sched.is_available()
                   and time.monotonic() < end):
                time.sleep(0.2)
                sched.update_managed_list()


    # What an attempt to dispatch depends on: who can take a configuration, what has
    # to be given and who has it
    def get_dispatch_state(self):
        reachable = [(elt.get_my_type(), elt.get_name()) for elt in self.elements
                     if elt.is_available() and elt.reachable]
        unassigned = [cfg_id for cfg_id, cfg in self.conf.confs.items() if not cfg.is_assigned]
        needs = [(r.get_name(), kind, cfg_id,
                  [sat.get_name() for sat in r.to_satellites_managed_by[kind][cfg_id]])
                 for r in self.realms
                 for kind, need_dispatch in r.to_satellites_need_dispatch.items()
                 for cfg_id, needed in need_dispatch.items() if needed]
        receivers = [rec.get_name() for rec in self.receivers if rec.need_conf]
        return reachable, unassigned, needs, receivers


    # Manage the dispatch
    # REF: doc/shinken-conf-dispatching.png (3)
    def dispatch(self):
        if not self.are_daemons_known():
            return

        # Ok, we pass at least one time in dispatch, so now errors are True errors
        self.first_dispatch_done = True

        # If no needed to dispatch, do not dispatch :)
        if self.dispatch_ok:
            self.last_attempt = None
        else:
            # A satellite can be missing for days: the attempt that did not work
            # is done again when something changed, or a little later
            now = time.monotonic()
            state = self.get_dispatch_state()
            same_attempt = self.last_attempt is not None and self.last_attempt[1] == state
            if same_attempt and now - self.last_attempt[0] < self.RETRY_INTERVAL:
                return
            self.last_attempt = (now, state)
            # What we already said about this attempt
            log_attempt = logger.debug if same_attempt else logger.info
            nb_dispatched = 0

            for r in self.realms:
                conf_to_dispatch = [cfg for cfg in r.confs.values() if not cfg.is_assigned]
                self.sort_confs_to_dispatch(conf_to_dispatch)
                nb_conf = len(conf_to_dispatch)
                if nb_conf > 0:
                    log_attempt("Dispatching Realm %s", r.get_name())
                    log_attempt('[%s] Dispatching %d/%d configurations',
                                r.get_name(), nb_conf, len(r.confs))

                # Now we get in scheds all scheduler of this realm and upper so
                # we will send them conf (in this order)
                scheds = self.get_scheduler_ordered_list(r)

                if nb_conf > 0:
                    print_string = '[%s] Schedulers order: %s' % (
                        r.get_name(), ','.join([s.get_name() for s in scheds]))
                    log_attempt(print_string)

                # Try to send only for alive members
                scheds = [s for s in scheds if s.is_available()]

                # Now we do the real job
                # every_one_need_conf = False
                for conf in conf_to_dispatch:
                    log_attempt('[%s] Dispatching configuration %s', r.get_name(), conf.id)

                    # If there is no alive schedulers, not good...
                    if len(scheds) == 0:
                        log_attempt('[%s] but there a no alive schedulers in this realm!',
                                    r.get_name())

                    candidates = [s for s in scheds if not self.must_keep_its_conf(s, conf)]
                    self.sort_schedulers_for_conf(candidates, conf)

                    # we need to loop until the conf is assigned
                    # or when there are no more schedulers available
                    while True:
                        try:
                            sched = candidates.pop()
                            scheds.remove(sched)
                        except IndexError:  # No more schedulers.. not good, no loop
                            # need_loop = False
                            # The conf does not need to be dispatch
                            cfg_id = conf.id
                            for kind in ('reactionner', 'poller', 'broker', 'receiver'):
                                r.to_satellites[kind][cfg_id] = None
                                r.to_satellites_need_dispatch[kind][cfg_id] = False
                                r.to_satellites_managed_by[kind][cfg_id] = []
                            break

                        log_attempt('[%s] Trying to send conf %d to scheduler %s',
                                    r.get_name(), conf.id, sched.get_name())
                        if not sched.need_conf:
                            log_attempt('[%s] The scheduler %s do not need conf, sorry',
                                        r.get_name(), sched.get_name())
                            continue

                        # We tag conf with the instance_name = scheduler_name
                        instance_name = sched.scheduler_name
                        # We give this configuration a new 'flavor'
                        conf.push_flavor = ((self.marks[conf.id] << self.MARK_POSITION)
                                            + random.randint(1, 1000000))
                        self.my_flavors.add(conf.push_flavor)
                        # REF: doc/shinken-conf-dispatching.png (3)
                        # REF: doc/shinken-scheduler-lost.png (2)
                        override_conf = sched.get_override_configuration()
                        satellites_for_sched = r.get_satellites_links_for_scheduler()
                        s_conf = r.serialized_confs[conf.id]
                        # Prepare the conf before sending it
                        conf_package = {
                            'conf': s_conf, 'override_conf': override_conf,
                            'modules': sched.modules, 'satellites': satellites_for_sched,
                            'instance_name': sched.scheduler_name, 'instance_id': conf.id,
                            'push_flavor': conf.push_flavor,
                            'skip_initial_broks': sched.skip_initial_broks,
                            'accept_passive_unknown_check_results':
                                sched.accept_passive_unknown_check_results,
                            'harakiri_threshold': sched.harakiri_threshold,
                            # statsd because OlivierHA love statsd
                            # and after some years of effort he manages to make me
                            # understand the powerfullness of metrics :)
                            'statsd_host': self.conf.statsd_host,
                            'statsd_port': self.conf.statsd_port,
                            'statsd_prefix': self.conf.statsd_prefix,
                            'statsd_enabled': self.conf.statsd_enabled,
                            'statsd_interval': self.conf.statsd_interval,
                            'statsd_types': self.conf.statsd_types,
                            'statsd_pattern': self.conf.statsd_pattern,
                        }

                        # If it does not answer, the other one may keep it
                        if sched.reachable:
                            self.release_conf(conf, sched)

                        t1 = time.time()
                        is_sent = sched.put_conf(conf_package)
                        logger.debug("Conf is sent in %d", time.time() - t1)
                        if not is_sent:
                            logger.warning('[%s] configuration dispatching error for scheduler %s',
                                           r.get_name(), sched.get_name())
                            continue

                        logger.info('[%s] Dispatch OK of conf in scheduler %s',
                                    r.get_name(), sched.get_name())
                        nb_dispatched += 1
                        self.last_logs.pop(('unmanaged', conf.id), None)

                        sched.conf = conf
                        sched.push_flavor = conf.push_flavor
                        sched.need_conf = False
                        conf.is_assigned = True
                        conf.assigned_to = sched
                        self.move_external_commands(conf, sched)

                        # We update all data for this scheduler
                        sched.managed_confs = {conf.id: conf.push_flavor}

                        # Now we generate the conf for satellites:
                        cfg_id = conf.id
                        for kind in ('reactionner', 'poller', 'broker', 'receiver'):
                            r.to_satellites[kind][cfg_id] = sched.give_satellite_cfg()
                            r.to_satellites_need_dispatch[kind][cfg_id] = True
                            r.to_satellites_managed_by[kind][cfg_id] = []

                        # Ok, the conf is dispatched, no more loop for this
                        # configuration
                        break

            # We pop conf to dispatch, so it must be no more conf...
            conf_to_dispatch = [cfg for cfg in self.conf.confs.values() if not cfg.is_assigned]
            nb_missed = len(conf_to_dispatch)
            if nb_missed > 0:
                self.log_change(logger.warning, 'schedulers',
                                "All schedulers configurations are not dispatched, %d are missing",
                                nb_missed)
            else:
                if nb_dispatched > 0:
                    logger.info("OK, all schedulers configurations are dispatched :)")
                self.last_logs.pop('schedulers', None)
                self.dispatch_ok = True

            # Sched without conf in a dispatch ok are set to no need_conf
            # so they do not raise dispatch where no use
            if self.dispatch_ok:
                for sched in self.schedulers.items.values():
                    if sched.conf is None:
                        # print "Tagging sched", sched.get_name(),
                        # "so it do not ask anymore for conf"
                        sched.need_conf = False

            arbiters_cfg = {}
            for arb in self.arbiters:
                arbiters_cfg[arb.id] = arb.give_satellite_cfg()

            # We put the satellites conf with the "new" way so they see only what we want
            for r in self.realms:
                for cfg in r.confs.values():
                    cfg_id = cfg.id
                    # flavor if the push number of this configuration send to a scheduler
                    flavor = cfg.push_flavor
                    for kind in ('reactionner', 'poller', 'broker', 'receiver'):
                        if r.to_satellites_need_dispatch[kind][cfg_id]:
                            cfg_for_satellite_part = r.to_satellites[kind][cfg_id]

                            # make copies of potential_react list for sort
                            satellites = []
                            for satellite in r.get_potential_satellites_by_type(kind):
                                satellites.append(satellite)
                            satellites = my_sort(satellites, alive_then_spare_then_deads)

                            # Only keep alive Satellites and reachable ones
                            satellites = [s for s in satellites
                                          if s.is_available() and s.reachable]

                            # If we got a broker, we make the list to pop a new
                            # item first for each scheduler, so it will smooth the load
                            # But the spare must stay at the end ;)
                            # WARNING : skip this if we are in a complet broker link realm
                            if kind == "broker" and not r.broker_complete_links:
                                nospare = [s for s in satellites if not s.spare]
                                # Should look over the list, not over
                                if len(nospare) != 0:
                                    idx = cfg_id % len(nospare)
                                    spares = [s for s in satellites if s.spare]
                                    new_satellites = nospare[idx:]
                                    for _b in nospare[: -idx + 1]:
                                        if _b not in new_satellites:
                                            new_satellites.append(_b)
                                    satellites = new_satellites
                                    satellites.extend(spares)

                            # Dump the order where we will send conf
                            satellite_string = "[%s] Dispatching %s satellite with order: " % (
                                r.get_name(), kind)
                            for satellite in satellites:
                                satellite_string += '%s (spare:%s), ' % (
                                    satellite.get_name(), str(satellite.spare))
                            log_attempt(satellite_string)

                            # Now we dispatch cfg to every one ask for it
                            nb_cfg_sent = 0
                            r.to_satellites_managed_by[kind][cfg_id] = []
                            for satellite in satellites:
                                # Send only if we need, and if we can
                                if (nb_cfg_sent < r.get_nb_of_must_have_satellites(kind) and
                                        satellite.is_available()):
                                    satellite.cfg['schedulers'][cfg_id] = cfg_for_satellite_part
                                    if satellite.manage_arbiters:
                                        satellite.cfg['arbiters'] = arbiters_cfg

                                    # Brokers should have poller/reactionners links too
                                    if kind == "broker":
                                        r.fill_broker_with_poller_reactionner_links(satellite)

                                    is_sent = False
                                    # Maybe this satellite already got this configuration,
                                    # so skip it
                                    if satellite.do_i_manage(cfg_id, flavor):
                                        log_attempt('[%s] Skipping configuration %d send '
                                                    'to the %s %s: it already got it',
                                                    r.get_name(), cfg_id, kind,
                                                    satellite.get_name())
                                        is_sent = True
                                    else:  # ok, it really need it :)
                                        log_attempt('[%s] Trying to send configuration to %s %s',
                                                    r.get_name(), kind, satellite.get_name())
                                        is_sent = satellite.put_conf(satellite.cfg)
                                        if is_sent:
                                            logger.info('[%s] Dispatch OK of configuration %s '
                                                        'to %s %s', r.get_name(), cfg_id, kind,
                                                        satellite.get_name())

                                    if is_sent:
                                        satellite.active = True
                                        # We change the satellite configuration, update our data
                                        satellite.known_conf_managed_push(cfg_id, flavor)

                                        nb_cfg_sent += 1
                                        r.to_satellites_managed_by[kind][cfg_id].append(satellite)

                                        # If we got a broker, the conf_id must be sent to only ONE
                                        # broker in a classic realm.
                                        if kind == "broker" and not r.broker_complete_links:
                                            break
                            # else:
                            #    #I've got enough satellite, the next ones are considered spares
                            if nb_cfg_sent == r.get_nb_of_must_have_satellites(kind):
                                logger.info("[%s] OK, no more %s sent need", r.get_name(), kind)
                                r.to_satellites_need_dispatch[kind][cfg_id] = False

            # And now we dispatch receivers. It's easier, they need ONE conf
            # in all their life :)
            for r in self.realms:
                for rec in r.receivers:
                    if rec.need_conf:
                        log_attempt('[%s] Trying to send configuration to receiver %s',
                                    r.get_name(), rec.get_name())
                        is_sent = False
                        if rec.reachable and rec.is_available():
                            is_sent = rec.put_conf(rec.cfg)
                        else:
                            log_attempt('[%s] Skyping configuration sent to offline receiver %s',
                                        r.get_name(), rec.get_name())
                        if is_sent:
                            rec.active = True
                            rec.need_conf = False
                            self.last_logs.pop(('receiver', rec.get_name()), None)
                            logger.info('[%s] Dispatch OK of configuration to receiver %s',
                                        r.get_name(), rec.get_name())
                        else:
                            self.log_change(logger.error, ('receiver', rec.get_name()),
                                            '[%s] Dispatching failed for receiver %s',
                                            r.get_name(), rec.get_name())
