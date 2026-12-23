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


class TestSchedCleanQueues(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_clean_sched_queues.cfg')

    # Try to generate a bunch of external commands
    # and see if they are drop like it should
    def test_sched_clean_queues(self):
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

        #host.__class__.obsess_over = True
        #host.obsess_over_host = True
        for i in range(1, 1001):
            host.get_obsessive_compulsive_processor_command()
        print("New len", len(host.actions))
        self.assertGreaterEqual(len(host.actions), 1000)
        self.sched.get_new_actions()
        print(len(self.sched.actions))
        # So get our 1000 external commands
        self.assertGreaterEqual(len(self.sched.actions), 1000)

        # Try to call the clean, they are just too many!
        self.sched.clean_queues()
        # Should have something like 16 event handler
        print(len(self.sched.actions))
        self.assertLess(len(self.sched.actions), 30)

        # Now for Notifications and co
        for i in range(1, 1001):
            host.create_notifications('PROBLEM')
        self.sched.get_new_actions()
        print(len(self.sched.actions))
        # So get our 1000 notifications
        self.assertGreaterEqual(len(self.sched.actions), 1000)

        # Try to call the clean, they are just too many!
        self.sched.clean_queues()
        print(len(self.sched.actions))
        self.assertLess(len(self.sched.actions), 30)

        #####  And now broks
        l = []
        for i in range(1, 1001):
            b = host.get_update_status_brok()
            l.append(b)
        host.broks = l

        self.sched.get_new_broks()
        print("LEn broks", len(self.sched.broks))
        self.assertGreaterEqual(len(self.sched.broks), 1000)
        self.sched.clean_queues()
        print("LEn broks", len(self.sched.broks))
        self.assertLess(len(self.sched.broks), 30)

    def test_event_handlers_without_contact(self):
        """The limit was 0 action without contact: the pending event handlers were lost"""
        self.sched.contacts = self.sched.contacts.__class__([])
        host = self.sched.hosts.find_by_name("test_host_0")
        for i in range(3):
            host.get_obsessive_compulsive_processor_command()
        self.sched.get_new_actions()
        self.assertEqual(3, len(self.sched.actions))
        self.sched.clean_queues()
        self.assertEqual(3, len(self.sched.actions))

    def test_newest_broks_are_kept(self):
        """The broker must have the last states, and be told about the lost ones"""
        broks = [Brok('update', {'nb': i}) for i in range(100)]
        max_broks = 5 * (len(self.sched.hosts) + len(self.sched.services))
        self.assertLess(max_broks, 100)
        self.sched.brokers = {'late': {'broks': list(broks), 'has_full_broks': False},
                              'fast': {'broks': broks[-2:], 'has_full_broks': False}}
        self.sched.broks = list(broks)
        self.sched.clean_queues()
        # A line of log comes after
        for e in self.sched.brokers.values():
            self.assertEqual('log', e['broks'].pop().type)
        self.assertEqual(broks[-max_broks:], self.sched.broks)
        self.assertEqual(broks[-max_broks:], self.sched.brokers['late']['broks'])
        self.assertEqual(broks[-2:], self.sched.brokers['fast']['broks'])

        self.sched.broks = []
        self.assertEqual(broks[-2:], self.sched.get_broks('fast'))
        # All the states come after the old broks that remain, and only once
        res = self.sched.get_broks('late')
        self.assertEqual(broks[-max_broks:], res[:max_broks])
        types = [b.type for b in res[max_broks:] if b.type != 'log']
        self.assertEqual(('clean_all_my_instance_id', 'initial_broks_done'), (types[0], types[-1]))
        self.assertEqual(len(self.sched.hosts), types.count('initial_host_status'))
        self.assertEqual(len(self.sched.services), types.count('initial_service_status'))
        self.assertEqual([], self.sched.get_broks('late'))

    def test_checks_with_dependencies(self):
        """A dropped check that waits for another one, or that another one waits for"""
        host = self.sched.hosts.find_by_name("test_host_0")
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")

        def link(waiting, awaited):
            waiting.status = 'waitdep'
            waiting.depend_on.append(awaited.id)
            awaited.depend_on_me.append(waiting)

        checks = [Check('scheduled', 'x', svc if i % 2 else host, 0) for i in range(100)]
        # Two old ones, dropped together, and couples of an old and a new one
        link(checks[0], checks[1])
        link(checks[2], checks[99])
        link(checks[98], checks[3])
        # This one was already removed
        link(checks[4], Check('scheduled', 'x', host, 0))
        self.sched.checks = {c.id: c for c in checks}
        svc.checks_in_progress = [c for c in checks if c.ref is svc]
        self.sched.clean_queues()

        kept = list(self.sched.checks.values())
        self.assertLess(len(kept), 50)
        for i in range(5):
            self.assertNotIn(checks[i], kept)
        self.assertEqual([], checks[99].depend_on_me)
        self.assertEqual([], checks[98].depend_on)
        self.assertEqual([c for c in kept if c.ref is svc], svc.checks_in_progress)
        # Nothing to wait for any more
        self.sched.consume_results()
        self.assertEqual('zombie', checks[98].status)


if __name__ == '__main__':
    unittest.main()
