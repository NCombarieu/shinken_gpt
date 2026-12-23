#!/usr/bin/env python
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

"""The arbiter gives the job of a dead daemon to a spare, and only of a dead one."""

import unittest

from fake_satellites import TIMEOUT, FakeSatellitesTest


class TestSchedulerFailover(FakeSatellitesTest):

    def setUp(self):
        super().setUp()
        self.master = self.daemons['scheduler-master']
        self.spare = self.daemons['scheduler-spare']
        self.poller = self.daemons['poller-1']
        self.tick(120)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual((1, 0, 1),
                         tuple(len(d.confs) for d in (self.master, self.spare, self.poller)))

    def pings(self, daemon, seconds):
        before = daemon.count('ping')
        self.tick(seconds)
        return daemon.count('ping') - before

    def test_busy_scheduler_keeps_its_configuration(self):
        """Unpickling a large configuration can take more than the timeout of the ping"""
        for failures in (1, 2):
            self.master.error = TIMEOUT
            self.assertEqual(failures, self.pings(self.master, 60 * failures))
            self.assertEqual(failures, self.link('scheduler-master').attempt)
            self.master.error = None
            self.tick(60)
            self.assertEqual(0, self.link('scheduler-master').attempt)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual((1, 0, 1),
                         tuple(len(d.confs) for d in (self.master, self.spare, self.poller)))
        self.assertEqual(0, self.master.count('wait_new_conf'))

    def test_no_answer_after_the_ping(self):
        for answer in (TIMEOUT, 'junk', ['junk'], {'junk': 1}):
            self.master.answers = {'what_i_managed': answer}
            self.tick(200)
            self.assertEqual('scheduler-master', self.manager(), answer)
        self.assertEqual((1, 0), (len(self.master.confs), len(self.spare.confs)))

    def test_silent_scheduler(self):
        """The machine does not answer any more: dead after max_check_attempts checks"""
        self.master.error = TIMEOUT
        elapsed = self.tick_until(lambda: self.manager() == 'scheduler-spare', 200)
        self.assertTrue(120 <= elapsed <= 180, elapsed)
        self.assertEqual(1, len(self.spare.confs))

    def test_killed_scheduler(self):
        """Nobody listens on the port: no need to wait for the next checks"""
        self.kill('scheduler-master')
        link = self.link('scheduler-master')
        self.tick_until(lambda: link.attempt, 60)
        self.assertEqual('scheduler-master', self.manager())
        self.tick(2)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual((1, 2), (len(self.spare.confs), len(self.poller.confs)))
        self.assertEqual('scheduler-spare', self.poller.confs[-1]['schedulers'][0]['name'])

    def test_scheduler_that_lost_its_configuration(self):
        self.master.managed = {}
        self.tick_until(lambda: len(self.master.confs) == 2, 60)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual([], self.spare.confs)

    def test_master_that_is_back_is_put_to_sleep(self):
        managed = dict(self.master.managed)
        self.kill('scheduler-master')
        self.tick(63)
        self.assertEqual('scheduler-spare', self.manager())
        self.start('scheduler-master')
        # It was only the network
        self.master.managed = managed
        self.tick(60)
        self.assertEqual({}, self.master.managed)
        self.assertEqual('scheduler-spare', self.manager())
        # And it can take the lead again
        self.kill('scheduler-spare')
        self.tick(63)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual(2, len(self.master.confs))


if __name__ == '__main__':
    unittest.main()
