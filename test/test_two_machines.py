# -*- coding: utf-8 -*-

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

"""Two machines with the same daemons: one of them does not answer any more, the other
one must have everything that is needed to go on.

A machine that is lost is worse than daemons that are killed: each request to it costs a
timeout, 3 seconds here.
"""

import time
import unittest

from fake_satellites import (ARBITERS, CONTACT, HOSTS, SATELLITES, TIMEOUT, FakeDaemon,
                             FakeSatellitesTest, daemon)

PORTS = {'scheduler': 7768, 'reactionner': 7769, 'poller': 7771, 'broker': 7772}


def machine(name, copies=1, spare=0, **properties):
    """The daemons of a machine. Like in the documentation, the pollers and the
    reactionners of both machines work"""
    return ''.join(
        daemon(kind, '%s-%s%d' % (kind, name, i), port,
               spare=spare if kind in ('scheduler', 'broker') else 0, **properties)
        for kind, port in PORTS.items() for i in range(copies))


class TwoMachines(FakeSatellitesTest):

    def load_machines(self, copies=1, **properties):
        self.objects = (HOSTS + CONTACT + ARBITERS + machine('a', copies, **properties)
                        + machine('b', copies, spare=1, **properties))
        FakeSatellitesTest.setUp(self)

    def setUp(self):
        self.load_machines()

    def lose_machine_a(self):
        for name, fake_daemon in self.daemons.items():
            if '-a' in name or name == 'arbiter-master':
                fake_daemon.error = TIMEOUT

    def machine_b_works(self):
        """The scheduler of b has the configuration, and its satellites know it"""
        flavor = self.arbiter_conf.confs[0].push_flavor
        for kind in PORTS:
            links = [daemon for name, daemon in self.daemons.items()
                     if name.startswith(kind + '-b')]
            if not any(daemon.managed.get(0) == flavor for daemon in links):
                return False
        return self.manager().startswith('scheduler-b')


class TestLostMachine(TwoMachines):

    def test_the_spare_arbiter_leads(self):
        """The other arbiter was on the lost machine"""
        for interval in (2, 5, 10, 15, 60):
            with self.subTest(check_interval=interval):
                self.load_machines(check_interval=interval)
                self.tick(3 * interval)
                self.lose_machine_a()
                self.start_arbiter('arbiter-spare')
                self.assertLess(self.tick_until(self.machine_b_works, 3600), 25)

    def test_a_daemon_that_never_runs(self):
        """The arbiter waits for it, as it may start at the same time, but not for long"""
        for interval in (2, 10, 60):
            with self.subTest(check_interval=interval):
                self.objects = (HOSTS + CONTACT + ARBITERS + daemon('reactionner', 'off', 7769)
                                + machine('a', check_interval=interval)
                                + machine('b', spare=1, check_interval=interval))
                FakeSatellitesTest.setUp(self)
                self.lose_machine_a()
                self.kill('off')
                self.start_arbiter('arbiter-spare')
                self.assertLess(self.tick_until(lambda: self.manager() == 'scheduler-b0', 60), 20)

    def test_the_arbiter_survives(self):
        """Three attempts for each daemon, that takes 4 seconds if it does not answer"""
        for copies, interval in ((1, 2), (1, 10), (1, 60), (4, 5), (4, 60)):
            with self.subTest(copies=copies, check_interval=interval):
                self.load_machines(copies, check_interval=interval)
                self.tick(3 * interval)
                self.lose_machine_a()
                self.daemons['arbiter-master'].error = None
                expected = 3 * max(interval, 4 * copies * len(PORTS))
                self.assertLess(self.tick_until(self.machine_b_works, 3600), expected + 25)

    def test_every_daemon_is_checked(self):
        """Whatever the number of silent daemons, and even if none of them is dead yet"""
        self.load_machines(5, check_interval=5, max_check_attempts=1000)
        self.lose_machine_a()
        self.tick(600)
        for link in self.links():
            if 'arbiter' not in link.get_name():
                with self.subTest(link.get_name()):
                    self.assertLess(time.time() - link.last_check, 5 * 5 * len(PORTS))


class TestSilentSchedulers(FakeSatellitesTest):
    """The other schedulers must keep what they run when an arbiter takes the lead"""

    objects = (HOSTS + CONTACT + ARBITERS + daemon('scheduler', 'scheduler-1', 7768)
               + daemon('scheduler', 'scheduler-2', 7768) + daemon('scheduler', 'scheduler-3', 7768)
               + daemon('scheduler', 'scheduler-4', 7768, spare=1) + SATELLITES)

    def who(self):
        """Scheduler -> its configurations"""
        return {name: list(fake.managed) for name, fake in self.daemons.items()
                if name.startswith('scheduler') and not fake.error}

    def setUp(self):
        super().setUp()
        self.tick(3)
        # An earlier failure: the spare has the configuration of scheduler-3, that is idle
        lost, = self.daemons['scheduler-3'].managed
        self.kill('scheduler-3')
        self.tick(65)
        self.start('scheduler-3')
        self.tick(65)
        self.before = self.who()
        self.assertEqual(([lost], []), (self.before['scheduler-4'], self.before['scheduler-3']))

    def check_nothing_moves(self, *silent):
        for name in silent:
            self.daemons[name].error = TIMEOUT
        self.start_arbiter('arbiter-spare')
        FakeDaemon.journal.clear()
        self.tick(20)
        after = self.who()
        self.assertEqual({name: confs for name, confs in self.before.items()
                          if confs and name not in silent},
                         {name: confs for name, confs in after.items() if name != 'scheduler-3'})
        # The idle one works for one of the silent ones
        self.assertIn(after['scheduler-3'], [self.before[name] for name in silent])
        self.assertNotIn('wait_new_conf', [path for _, path in FakeDaemon.journal])

    def test_one_silent_scheduler(self):
        self.check_nothing_moves('scheduler-1')

    def test_two_silent_schedulers(self):
        self.check_nothing_moves('scheduler-1', 'scheduler-2')

    def test_the_other_arbiter_is_needed(self):
        """No scheduler can take a configuration any more, although the others answer. An arbiter
        that reaches more machines must lead, see Arbiter.is_leading"""
        self.assertTrue(self.dispatcher.can_give_all_confs())
        for name, expected in (('scheduler-1', True), ('scheduler-2', False)):
            self.daemons[name].error = TIMEOUT
            self.tick(65)
            self.assertIs(expected, self.dispatcher.can_give_all_confs())
            self.tick(180)
            self.assertIs(expected, self.dispatcher.can_give_all_confs())
        self.daemons['scheduler-2'].error = None
        self.tick(65)
        self.assertTrue(self.dispatcher.can_give_all_confs())

    def test_realm_without_hosts(self):
        """Nobody needs its scheduler"""
        realms = "define realm{\n realm_name %s\n%s}\n"
        self.reload(self.objects + realms % ('All', ' default 1\n realm_members Empty\n')
                    + realms % ('Empty', '')
                    + daemon('scheduler', 'scheduler-5', 7768, realm='Empty'))
        for name in ('scheduler-4', 'scheduler-5'):
            self.daemons[name].error = TIMEOUT
        self.tick(65)
        self.assertNotIn(None, [self.link('scheduler-%d' % i).conf for i in (1, 2, 3)])
        self.assertTrue(self.dispatcher.can_give_all_confs())

    def test_first_dispatch_does_not_wait_for_ever(self):
        """Each silent scheduler is only asked once before it"""
        for name in ('scheduler-1', 'scheduler-2', 'scheduler-3'):
            self.daemons[name].error = TIMEOUT
        self.start_arbiter('arbiter-spare')
        self.assertLess(self.tick_until(
            lambda: self.link('scheduler-4').conf is not None, 60), 15)


if __name__ == '__main__':
    unittest.main()
