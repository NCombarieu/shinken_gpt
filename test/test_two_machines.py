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

from fake_satellites import ARBITERS, CONTACT, HOSTS, TIMEOUT, FakeSatellitesTest, daemon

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


if __name__ == '__main__':
    unittest.main()
