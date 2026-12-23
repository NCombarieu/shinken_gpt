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

from fake_satellites import REFUSED, TIMEOUT, FakeDaemon, FakeSatellitesTest, daemon

from shinken.dispatcher import Dispatcher
from shinken.http_client import HTTPAbandoned, HTTPException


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

    def test_arbiter_that_stops(self):
        """It does not wait for the answers: this tells nothing about the scheduler"""
        self.master.error = HTTPAbandoned()
        self.assertEqual(1, self.pings(self.master, 60))
        self.assertEqual(0, self.link('scheduler-master').attempt)

    def test_scheduler_that_lost_its_configuration(self):
        self.master.managed = {}
        self.tick_until(lambda: len(self.master.confs) == 2, 60)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual([], self.spare.confs)

    def test_master_that_is_back_is_put_to_sleep(self):
        # It is only the network, it still manages its configuration
        self.master.error = REFUSED
        self.tick(63)
        self.assertEqual('scheduler-spare', self.manager())
        self.master.error = None
        self.tick(60)
        self.assertEqual({}, self.master.managed)
        self.assertEqual('scheduler-spare', self.manager())
        # And it can take the lead again
        self.kill('scheduler-spare')
        self.tick(63)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual(2, len(self.master.confs))

    def test_dead_scheduler_that_is_back(self):
        self.kill('scheduler-master')
        self.kill('scheduler-spare')
        self.tick(70)
        self.assertIsNone(self.manager())
        self.assertTrue(10 <= self.pings(self.master, 60) <= 13)
        self.start('scheduler-spare')
        self.assertLessEqual(self.tick_until(lambda: self.manager() == 'scheduler-spare', 60), 6)

    def test_silent_dead_scheduler_does_not_slow_down_the_arbiter(self):
        """Each attempt costs 3 seconds, if nothing answers at this address"""
        self.master.error = TIMEOUT
        self.tick(200)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual(10, self.pings(self.master, 600))

    def test_time_of_the_system_is_set_back(self):
        for name in ('scheduler-master', 'poller-1'):
            self.link(name).last_check += 24 * 3600
            self.assertEqual(1, self.pings(self.daemons[name], 1))


class TestNewArbiter(FakeSatellitesTest):
    """The other daemons already run when an arbiter takes the lead"""

    def setUp(self):
        super().setUp()
        self.master = self.daemons['scheduler-master']
        self.spare = self.daemons['scheduler-spare']
        self.tick()
        self.kill('scheduler-master')
        self.tick(65)
        self.assertEqual('scheduler-spare', self.manager())
        self.start('scheduler-master')
        self.tick(65)
        self.assertEqual('scheduler-spare', self.manager())

    def start_arbiter(self, name):
        super().start_arbiter(name)
        for fake_daemon in self.daemons.values():
            fake_daemon.calls.clear()
        FakeDaemon.journal.clear()

    def test_spare_arbiter_does_not_move_the_configurations(self):
        """The states that the scheduler did not save yet would be lost"""
        self.start_arbiter('arbiter-spare')
        self.tick(3)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual((0, 1, 0), (self.master.count('put_conf'), self.spare.count('put_conf'),
                                     self.spare.count('wait_new_conf')))

    def test_master_arbiter_comes_back_to_the_nominal_scheduler(self):
        """Once the other one has saved its retention, that they may share"""
        self.spare.release_time = 3
        self.start_arbiter('arbiter-master')
        self.tick()
        self.assertEqual('scheduler-master', self.manager())
        journal = FakeDaemon.journal
        put_conf = journal.index(('scheduler-master', 'put_conf'))
        self.assertLess(journal.index(('scheduler-spare', 'wait_new_conf')), put_conf)
        self.assertEqual(4, journal[:put_conf].count(('scheduler-spare', 'what_i_managed')))
        self.assertEqual({}, self.spare.managed)

    def test_scheduler_that_does_not_give_its_configuration_back(self):
        self.spare.release_time = 1000
        self.start_arbiter('arbiter-master')
        self.assertLessEqual(self.tick(), 6)
        self.assertEqual('scheduler-master', self.manager())

    def test_nominal_scheduler_that_is_still_dead(self):
        for name in ('arbiter-master', 'arbiter-spare'):
            self.kill('scheduler-master')
            self.start_arbiter(name)
            self.tick(3)
            self.assertEqual('scheduler-spare', self.manager())
            self.assertEqual((1, 0), (self.spare.count('put_conf'),
                                      self.spare.count('wait_new_conf')))


    def test_spare_arbiter_that_takes_the_lead_again(self):
        """It uses the same configuration if the master gave it no other one"""
        self.start_arbiter('arbiter-spare')
        self.tick(3)
        conf = self.arbiter_conf
        # The master leads during some time, and moves the configuration
        self.start_arbiter('arbiter-master')
        self.tick(3)
        self.assertEqual('scheduler-master', self.manager())
        self.dispatcher = Dispatcher(conf, self.link('arbiter-spare'))
        self.arbiter_conf = conf
        self.tick(61)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual({}, self.spare.managed)
        # And the other one can still replace it
        self.kill('scheduler-master')
        self.tick(65)
        self.assertEqual('scheduler-spare', self.manager())


class TestSpareSatellites(FakeSatellitesTest):

    kinds = {'poller': 7771, 'reactionner': 7769, 'broker': 7772, 'receiver': 7773}
    objects = (FakeSatellitesTest.objects + daemon('receiver', 'receiver-1', 7773)
               + ''.join(daemon(kind, kind + '-spare', port, spare=1)
                         for kind, port in kinds.items()))

    def test_failover_of_each_kind(self):
        self.tick(2)
        for kind in self.kinds:
            with self.subTest(kind):
                master, spare = self.daemons[kind + '-1'], self.daemons[kind + '-spare']
                managed = {0: self.link('scheduler-master').push_flavor}
                self.assertEqual((managed, {}), (master.managed, spare.managed))
                self.kill(master.name)
                self.tick(65)
                self.assertEqual(managed, spare.managed)
                self.assertTrue(self.dispatcher.dispatch_ok)
                self.start(master.name)
                self.tick(65)
                self.assertEqual(({}, managed), (master.managed, spare.managed))
                self.kill(spare.name)
                self.tick(65)
                self.assertEqual((managed, {}), (master.managed, spare.managed))


class TestSpareArbiter(FakeSatellitesTest):
    """The master gives its configuration to the spare, and prevents it from running"""

    def setUp(self):
        super().setUp()
        self.spare = self.daemons['arbiter-spare']
        self.tick(60)
        self.assertEqual([self.arbiter_conf.whole_conf_pack], self.spare.confs)

    def requests(self, seconds):
        before = len(self.spare.calls)
        self.tick(seconds)
        return self.spare.calls[before:]

    def test_nominal(self):
        requests = self.requests(30)
        self.assertLess(28, requests.count('do_not_run'))
        self.assertEqual({'have_conf', 'do_not_run', 'ping', 'what_i_managed'}, set(requests))

    def test_dead_spare(self):
        for error in (REFUSED, TIMEOUT):
            self.spare.error = error
            self.spare.got_conf = False
            self.tick_until(lambda: not self.link('arbiter-spare').alive, 200)
            requests = self.requests(600)
            self.assertEqual({'ping'}, set(requests))
            self.assertLessEqual(len(requests), 10 if error is TIMEOUT else 120)
            nb_confs = len(self.spare.confs)
            self.spare.error = None
            self.tick(60)
            self.assertEqual(nb_confs + 1, len(self.spare.confs))
            self.assertEqual('do_not_run', self.spare.calls[-1])

    def test_slow_spare(self):
        """We do not know if it has the configuration: do not send it all"""
        self.spare.answers['have_conf'] = TIMEOUT
        requests = self.requests(60)
        self.assertLessEqual(requests.count('have_conf'), 4)
        self.assertEqual(0, requests.count('put_conf') + requests.count('do_not_run'))

    def test_spare_that_refuses_the_configuration(self):
        self.spare.got_conf = False
        self.spare.answers['put_conf'] = HTTPException('error 413')
        requests = self.requests(5)
        self.assertEqual(5, requests.count('put_conf'))
        self.assertEqual(0, requests.count('do_not_run'))


class TestDegradedCluster(FakeSatellitesTest):
    """A daemon that is stopped for days is not a reason to work at each turn"""

    objects = (FakeSatellitesTest.objects + daemon('poller', 'poller-2', 7771)
               + daemon('receiver', 'receiver-1', 7773))

    def setUp(self):
        super().setUp()
        self.log.load_obj(self.sched)
        self.tick()
        self.kill('poller-2')
        self.tick(70)

    def test_logs_and_requests_are_bounded(self):
        self.assertEqual(1, len(self.get_log_match('Missing satellite poller')))
        daemons = [d for name, d in self.daemons.items() if name != 'arbiter-spare']
        nb_confs = [len(d.confs) for d in daemons]
        self.clear_logs()
        self.tick(300)
        self.assertEqual([], self.get_log_match('(?i)dispatch|satellite|configuration|trying'))
        self.assertEqual(nb_confs, [len(d.confs) for d in daemons])
        self.assertEqual(0, self.daemons['poller-1'].count('wait_new_conf'))

    def test_attempts_are_spaced(self):
        """The poller refuses its configuration: we do not insist at each turn"""
        self.daemons['poller-2'].answers['put_conf'] = HTTPException('error 500')
        self.start('poller-2')
        self.tick(60)
        before = self.daemons['poller-2'].count('put_conf')
        self.tick(60)
        self.assertTrue(5 <= self.daemons['poller-2'].count('put_conf') - before <= 13)
        self.daemons['poller-2'].answers = {}
        self.tick(60)
        self.assertEqual(1, len(self.daemons['poller-2'].confs[1:]))

    def test_return_to_normal(self):
        poller = self.daemons['poller-2']
        self.start('poller-2')
        self.tick_until(lambda: self.link('poller-2').alive, 61)
        # At the same turn
        self.assertEqual(2, len(poller.confs))
        self.tick()
        self.assertTrue(self.dispatcher.dispatch_ok)
        self.assertEqual(1, len(self.get_log_match('Enough satellites poller')))
        self.kill('poller-2')
        self.tick(70)
        self.assertEqual(2, len(self.get_log_match('Missing satellite poller')))

    def test_failover_is_not_delayed(self):
        """Something else is missing, and we have just tried to give it"""
        self.link('poller-1').last_check = 0
        self.daemons['poller-1'].managed = {}
        self.tick()
        self.assertEqual(2, len(self.daemons['poller-1'].confs))
        self.kill('scheduler-master')
        self.tick_until(lambda: not self.link('scheduler-master').alive, 70)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual(3, len(self.daemons['poller-1'].confs))
        self.assertEqual(1, len(self.get_log_match('had the configuration 0 but is dead')))

    def test_no_scheduler_at_all(self):
        self.kill('scheduler-master')
        self.kill('scheduler-spare')
        self.tick(70)
        self.assertEqual(1, len(self.get_log_match('configuration 0 is unmanaged')))
        self.clear_logs()
        self.tick(300)
        self.assertEqual([], self.get_log_match('(?i)dispatch|satellite|unmanaged|trying'))
        self.start('scheduler-spare')
        self.tick_until(lambda: self.link('scheduler-spare').alive, 61)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual(1, len(self.get_log_match('OK, all schedulers configurations')))


class TestSeveralBrokers(FakeSatellitesTest):

    objects = FakeSatellitesTest.objects + daemon('broker', 'broker-2', 7772)

    def test_one_broker_is_enough_for_a_configuration(self):
        self.log.load_obj(self.sched)
        self.tick(3)
        self.assertTrue(self.dispatcher.dispatch_ok)
        self.assertEqual([], self.get_log_match('Missing satellite'))
        brokers = [self.daemons[name] for name in ('broker-1', 'broker-2')]
        self.assertEqual([0, 1], sorted(len(broker.confs) for broker in brokers))
        # The other one can replace it
        owner, other = sorted(brokers, key=lambda broker: len(broker.confs), reverse=True)
        self.kill(owner.name)
        self.tick(63)
        self.assertEqual(1, len(other.confs))
        self.tick()
        self.assertTrue(self.dispatcher.dispatch_ok)

    def test_complete_links(self):
        """Each broker gets all the configurations"""
        self.arbiter_conf.realms.find_by_name('Default').broker_complete_links = True
        self.tick(3)
        self.assertTrue(self.dispatcher.dispatch_ok)
        for name in ('broker-1', 'broker-2'):
            self.assertEqual(1, len(self.daemons[name].confs))


class TestSchedulerWithoutSpare(FakeSatellitesTest):
    """Nobody can replace a dead scheduler: its hosts stay visible in the broker."""

    objects = ''.join(FakeSatellitesTest.objects.split(daemon('scheduler', 'scheduler-spare', 7768,
                                                              spare=1)))
    second = (daemon('scheduler', 'scheduler-2', 7768)
              + daemon('broker', 'broker-2', 7772, spare=1))

    def setUp(self):
        self.objects += self.second
        super().setUp()
        self.tick(5)
        self.broker = self.daemons['broker-1']
        self.poller = self.daemons['poller-1']
        self.assertEqual({0, 1}, set(self.broker.managed))

    def kill_scheduler(self, name):
        self.kill(name)
        self.tick_until(lambda: not self.link(name).alive, 70)
        self.tick(30)

    def conf_of(self, name):
        return next(cfg.id for cfg in self.arbiter_conf.confs.values()
                    if cfg.assigned_to is self.link(name))

    def test_one_of_two(self):
        lost, alive = self.conf_of('scheduler-2'), self.conf_of('scheduler-master')
        self.kill_scheduler('scheduler-2')
        self.assertEqual({lost: 0, alive: self.broker.managed[alive]}, self.broker.managed)
        self.assertEqual([alive], list(self.poller.managed))
        # It is told only once, and nothing is forgotten
        self.assertEqual(1, self.broker.count('scheduler_is_down'))
        self.assertEqual(0, self.broker.count('remove_from_conf'))

        self.start('scheduler-2')
        self.tick(70)
        flavors = self.daemons['scheduler-2'].managed
        self.assertEqual([lost], list(flavors))
        self.assertEqual(flavors[lost], self.broker.managed[lost])

    def test_the_arbiter_restarts_during_the_outage(self):
        self.kill_scheduler('scheduler-2')
        self.start_arbiter('arbiter-master')
        self.tick(130)
        # The configurations are the same ones, but it may be another one that waits
        alive = self.conf_of('scheduler-master')
        self.assertEqual({1 - alive: 0, alive: self.daemons['scheduler-master'].managed[alive]},
                         self.broker.managed)
        self.assertEqual(0, self.broker.count('remove_from_conf'))
        self.assertEqual(0, self.broker.count('wait_new_conf'))

    def test_all_of_them(self):
        for name in ('scheduler-2', 'scheduler-master'):
            self.kill_scheduler(name)
        self.assertEqual({0: 0, 1: 0}, self.broker.managed)
        self.assertEqual(0, self.broker.count('wait_new_conf'))
        # The poller has nothing to do any more
        self.assertEqual({}, self.poller.managed)
        self.assertEqual(1, self.poller.count('wait_new_conf'))

    def test_the_other_broker_has_the_job(self):
        """The broker was only unreachable: it must forget what another one shows."""
        lost, alive = self.conf_of('scheduler-2'), self.conf_of('scheduler-master')
        self.broker.error = TIMEOUT
        self.kill('scheduler-2')
        self.tick(300)
        self.assertEqual([alive], list(self.daemons['broker-2'].managed))
        self.broker.error = None
        self.tick(70)
        self.assertEqual({lost: 0}, self.broker.managed)
        self.start('scheduler-2')
        self.tick(70)
        self.assertEqual({lost}, set(self.broker.managed))
        self.assertEqual({alive}, set(self.daemons['broker-2'].managed))


if __name__ == '__main__':
    unittest.main()
