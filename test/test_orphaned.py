#!/usr/bin/env python
# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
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

#
# This file is used to test reading and processing of config files
#

from __future__ import print_function
from __future__ import absolute_import
from shinken_test import *
from shinken.check import Check
from shinken.eventhandler import EventHandler
from shinken.notification import Notification


class TestOrphaned(ShinkenTest):
    # Uncomment this is you want to use a specific configuration
    # for your test
    #def setUp(self):
    #    self.setup_with_file('etc/shinken_1r_1h_1s.cfg')

    def test_orphaned(self):
        #
        # Config is not correct because of a wrong relative path
        # in the main config file
        #
        print("Get the hosts and services")
        now = time.time()
        host = self.sched.hosts.find_by_name("test_host_0")
        host.checks_in_progress = []
        host.act_depend_of = []  # ignore the router
        router = self.sched.hosts.find_by_name("test_router_0")
        router.checks_in_progress = []
        router.act_depend_of = []  # ignore the router
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        svc.checks_in_progress = []
        svc.act_depend_of = []  # no hostchecks on critical checkresults

        #self.scheduler_loop(2, [[host, 0, 'UP | value1=1 value2=2'], [router, 0, 'UP | rtt=10'], [svc, 2, 'BAD | value1=0 value2=0']])
        #self.assertEqual('UP', host.state)
        #self.assertEqual('HARD', host.state_type)

        svc.schedule()
        print(svc.actions)
        self.sched.get_new_actions()
        for c in self.sched.checks.values():
            print(c)
            # simulate a orphaned situation
            c.t_to_go = now - 301
            c.status = 'inpoller'

        self.sched.check_orphaned()

        # Should be available to poller now :)
        for c in self.sched.checks.values():
            self.assertEqual('scheduled', c.status)

        # And we correctly raise the log
        self.assert_any_log_match('checks never came back for the satellite')

    def test_late_actions_are_not_orphans(self):
        """After an outage of the satellites, actions are taken long after their time"""
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        contact = self.sched.contacts.find_by_name('test_contact')
        late = time.time() - 1000
        chk = Check('scheduled', 'x', svc, late)
        ev = EventHandler('x', ref=svc)
        ev.t_to_go = late
        notif = Notification('PROBLEM', 'scheduled', 'x', None, svc, contact, late)
        self.sched.checks = {chk.id: chk}
        self.sched.actions = {ev.id: ev, notif.id: notif}

        def take():
            taken = self.sched.get_to_run_checks(True, True, worker_name='w1')
            # The time is only for the scheduler
            self.assertFalse([a for a in taken if hasattr(a, 'polled_at')])
            return sorted(a.id for a in taken)

        everything = sorted([chk.id, ev.id, notif.id])
        for i in range(2):
            self.assertEqual(everything, take())
            for j in range(2):
                self.sched.check_orphaned()
                self.assertEqual(['inpoller'] * 3, [a.status for a in (chk, ev, notif)])
                self.assertEqual([], take())
                time.sleep(150)
            # Really lost
            time.sleep(svc.time_to_orphanage - 299)
            self.sched.check_orphaned()
            self.assertEqual(['scheduled'] * 3, [a.status for a in (chk, ev, notif)])

    def test_a_lost_alert_is_sent_again_even_without_orphans(self):
        """time_to_orphanage is documented for the checks: with 0, the alerts that a dead
        reactionner had taken were never sent"""
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        contact = self.sched.contacts.find_by_name('test_contact')
        for disable in (lambda: setattr(svc, 'time_to_orphanage', 0),
                        lambda: setattr(svc.__class__, 'check_for_orphaned', False)):
            svc.time_to_orphanage = 300
            svc.__class__.check_for_orphaned = True
            disable()
            now = time.time()
            chk = Check('scheduled', 'x', svc, now)
            ev = EventHandler('x', ref=svc)
            notif = Notification('PROBLEM', 'scheduled', 'x', None, svc, contact, now)
            self.sched.checks = {chk.id: chk}
            self.sched.actions = {ev.id: ev, notif.id: notif}
            self.assertEqual(3, len(self.sched.get_to_run_checks(True, True, worker_name='w1')))
            time.sleep(299)
            self.sched.check_orphaned()
            self.assertEqual(['inpoller'] * 3, [a.status for a in (chk, ev, notif)])
            time.sleep(2)
            self.sched.check_orphaned()
            self.assertEqual(['inpoller', 'inpoller', 'scheduled'],
                             [a.status for a in (chk, ev, notif)])
        svc.__class__.check_for_orphaned = True


if __name__ == '__main__':
    unittest.main()
