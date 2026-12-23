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

from fake_satellites import (ARBITERS, CONTACT, HOSTS, REFUSED, SATELLITES, TIMEOUT, FakeDaemon,
                             FakeSatellitesTest, daemon)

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
        for answer in (TIMEOUT, 'junk', ['junk'], {'junk': 1}, {'0': 'junk'}, {'0': None}):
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

    def test_scheduler_restarted_with_another_secret(self):
        """It still answers to the ping, but nothing can be asked to it"""
        self.master.refuses_secret = True
        self.master.managed = {}
        link = self.link('scheduler-master')
        with self.assertLogs('Shinken', 'WARNING') as logs:
            self.tick_until(lambda: link.attempt, 60)
            self.assertEqual('scheduler-master', self.manager())
            self.tick(2)
        self.assertIn('Add failed attempt to scheduler-master (1/3) 401, it refuses our '
                      'shared secret', logs.output[0])
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual((1, 2), (len(self.spare.confs), len(self.poller.confs)))
        # Restarted with the right one
        self.master.refuses_secret = False
        self.tick(60)
        self.assertTrue(link.alive)
        self.kill('scheduler-spare')
        self.tick(63)
        self.assertEqual('scheduler-master', self.manager())

    def test_every_daemon_refuses_the_secret_of_the_arbiter(self):
        """Only the arbiter was restarted: they still work together"""
        managed = dict(self.master.managed)
        for fake_daemon in self.daemons.values():
            fake_daemon.refuses_secret = True
        self.tick(300)
        self.assertEqual(managed, self.master.managed)
        self.assertEqual((1, 0, 1),
                         tuple(len(d.confs) for d in (self.master, self.spare, self.poller)))
        for fake_daemon in self.daemons.values():
            fake_daemon.refuses_secret = False
        self.tick(60)
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual([], self.spare.confs)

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


class TestConfigurationsThatRun(FakeSatellitesTest):
    """An arbiter starts while some schedulers are dead: each configuration that runs goes on
    where it is, or goes back from a spare scheduler to a nominal one that is free"""

    objects = (FakeSatellitesTest.objects + daemon('scheduler', 'scheduler-2', 7768)
               + daemon('scheduler', 'scheduler-3', 7768)
               + daemon('scheduler', 'scheduler-spare-2', 7768, spare=1))

    # What each scheduler runs when the arbiter starts, None if it is dead
    names = ('scheduler-master', 'scheduler-2', 'scheduler-3', 'scheduler-spare',
             'scheduler-spare-2')

    def check(self, arbiter, before, after):
        self.assertEqual([0, 1, 2], sorted(self.arbiter_conf.confs))
        for name, cfg_id in zip(self.names, before):
            self.start(name)
            self.daemons[name].managed = {} if cfg_id in (None, '-') else {cfg_id: 7}
            if cfg_id is None:
                self.kill(name)
        with self.subTest(arbiter=arbiter, before=before):
            self.start_arbiter(arbiter)
            self.tick(20)
            result = [next(iter(self.daemons[name].managed), '-') for name in self.names]
            self.assertEqual(after, result)

    def test_spare_arbiter(self):
        for before, after in (
                # The schedulers of 0 and of 1 are dead, one spare is dead too
                ([None, None, 2, '-', None], ['-', '-', 2, 0, '-']),
                ([None, 1, 2, None, None], ['-', 1, 2, '-', '-']),
                ([None, 0, None, 1, None], ['-', 0, '-', 1, '-']),
                ([None, 1, 2, 0, '-'], ['-', 1, 2, 0, '-']),
                (['-', 1, 2, 0, '-'], ['-', 1, 2, 0, '-']),
                ([2, 1, 0, '-', '-'], [2, 1, 0, '-', '-'])):
            self.check('arbiter-spare', before, after)

    def test_master_arbiter(self):
        for before, after in (
                ([None, 1, 2, None, None], ['-', 1, 2, '-', '-']),
                ([None, 0, None, 1, None], ['-', 0, '-', 1, '-']),
                ([None, 0, 1, 2, None], ['-', 0, 1, 2, '-']),
                ([None, 1, 2, 0, '-'], ['-', 1, 2, 0, '-']),
                (['-', 1, 2, 0, '-'], [0, 1, 2, '-', '-']),
                (['-', '-', 1, 2, 0], [2, 0, 1, '-', '-']),
                ([None, '-', 1, 2, None], ['-', 0, 1, 2, '-']),
                ([2, 1, 0, '-', '-'], [2, 1, 0, '-', '-'])):
            self.check('arbiter-master', before, after)

    def test_all_the_machines_restart(self):
        """One of them does not come back. Each scheduler can have its own retention file: the
        other ones need the hosts that they had"""
        self.tick(5)
        before = [next(iter(self.daemons[name].managed), None) for name in self.names]
        self.assertEqual([0, 1, 2], sorted(before[:3]))
        for dead in range(3):
            for arbiter in ('arbiter-master', 'arbiter-spare'):
                managed = ['-'] * 3 + [None] * 2
                managed[dead] = None
                after = [cfg_id if i != dead and i < 3 else '-' for i, cfg_id in enumerate(before)]
                self.check(arbiter, managed, after)

    def test_scheduler_that_is_silent_when_the_configurations_are_given(self):
        """All the machines restart. This one does not answer, but it is not dead yet, and it is
        tried again: the living ones must keep their hosts, whose states they have"""
        self.tick(5)
        nominal = [next(iter(self.daemons[name].managed)) for name in self.names[:3]]
        for silent in range(3):
            for arbiter in ('arbiter-master', 'arbiter-spare'):
                fake_daemon = self.daemons[self.names[silent]]
                fake_daemon.answers['put_conf'] = TIMEOUT
                after = [cfg_id if i != silent else '-' for i, cfg_id in enumerate(nominal)]
                self.check(arbiter, ['-'] * 3 + [None] * 2, after + ['-'] * 2)
                # Its machine works again
                fake_daemon.answers.clear()
                self.tick(70)
                self.assertEqual(nominal, [next(iter(self.daemons[name].managed), None)
                                           for name in self.names[:3]])

    def test_scheduler_that_refuses_its_configuration(self):
        """The others must not lose theirs"""
        self.daemons['scheduler-2'].answers['put_conf'] = HTTPException('error 500')
        self.check('arbiter-master', [0, 1, 2, None, None], [0, 1, 2, '-', '-'])


class TestWeightOfSchedulers(FakeSatellitesTest):

    objects = (HOSTS + CONTACT + ARBITERS + SATELLITES
               + ''.join(daemon('scheduler', 'scheduler-%d' % i, 7768, weight=weight)
                         for i, weight in enumerate((0, 1, 3))))

    def test_each_one_has_the_hosts_of_its_weight(self):
        self.tick(3)
        for start in (lambda: None, lambda: self.start_arbiter('arbiter-master')):
            start()
            self.tick(3)
            self.assertEqual([0, 1, 3], [len(self.link('scheduler-%d' % i).conf.hosts)
                                         for i in range(3)])

    def test_scheduler_added_to_the_ones_that_run(self):
        """Their configurations got other numbers. Each one must not keep its number"""
        for added in range(3):
            names = ['scheduler-%d' % i for i in range(3)]
            for name in names:
                self.daemons[name].managed = {}
            others = [name for name in reversed(names) if name != 'scheduler-%d' % added]
            for cfg_id, name in enumerate(others):
                self.daemons[name].managed = {cfg_id: 7}
            with self.subTest(added=added):
                self.start_arbiter('arbiter-master')
                self.tick(3)
                self.assertEqual([0, 1, 3], [len(self.link(name).conf.hosts) for name in names])


class TestSchedulersAddedOrRemoved(FakeSatellitesTest):
    """The configurations get other ids, in all the realms. The states of the hosts are in the
    scheduler that runs them, then in its retention file: they must not move for that"""

    SPARES = ''.join(daemon('scheduler', 'scheduler-spare-%d' % i, 7768, spare=1)
                     for i in (1, 2))

    @classmethod
    def cluster(cls, north=('n1',), south=('s1', 's2'), weights={}):
        """Two realms, their schedulers, and six hosts in each one"""
        realms = {'North': north, 'South': south}
        return (CONTACT + ARBITERS + SATELLITES + cls.SPARES
                + 'define realm{\n realm_name All\n realm_members North,South\n default 1\n}\n'
                + ''.join('define realm{\n realm_name %s\n}\n' % realm
                          + ''.join(daemon('scheduler', name, 7768, realm=realm,
                                           weight=weights.get(name, 1)) for name in names)
                          + ''.join('define host{\n use gen-host\n host_name %s-%d\n contacts admin'
                                    '\n realm %s\n}\n' % (realm, i, realm) for i in range(6))
                          for realm, names in realms.items()))

    def setUp(self):
        self.objects = self.cluster()
        super().setUp()
        self.tick(3)

    def who(self, realm=''):
        """Scheduler -> the hosts of this realm that it runs"""
        who = {link.get_name(): [name for name in self.names(link.conf.hosts) if realm in name]
               for link in self.arbiter_conf.schedulers if link.conf is not None}
        return {name: hosts for name, hosts in who.items() if hosts}

    def restart_everything(self):
        for fake_daemon in self.daemons.values():
            fake_daemon.managed = {}
        self.start_arbiter('arbiter-master')
        self.tick(5)

    def test_in_another_realm(self):
        before = self.who('South')
        self.assertEqual([3, 3], [len(hosts) for hosts in before.values()])
        for north in (('n1', 'n2'), ('n0', 'n1', 'n2'), ('n2',), ('n1',)):
            for arbiter in ('arbiter-spare', 'arbiter-master'):
                with self.subTest(arbiter, north=north):
                    self.reload(self.cluster(north=north), arbiter)
                    self.tick(5)
                    self.assertEqual(before, self.who('South'))
                    self.assertEqual(set(north), set(self.who('North')))
            with self.subTest('full stop', north=north):
                self.restart_everything()
                self.assertEqual(before, self.who('South'))

    def test_in_the_same_realm(self):
        """Some hosts have to move, but only once: not at the next full stop"""
        for south in (('s1', 's2', 's3'), ('s0', 's1', 's2', 's3'), ('s1', 's3'), ('s3',)):
            with self.subTest(south=south):
                self.reload(self.cluster(south=south))
                self.tick(5)
                before = self.who()
                self.assertEqual({'n1', *south}, set(before))
                self.start_arbiter('arbiter-master')
                self.tick(5)
                self.assertEqual(before, self.who())
                self.restart_everything()
                self.assertEqual(before, self.who())

    def test_while_a_spare_scheduler_works(self):
        before = self.who()
        for dead in ('s1', 's2'):
            self.kill(dead)
            self.tick(65)
            spare, = [name for name in self.who() if 'spare' in name]
            self.assertEqual(before[dead], self.who()[spare])
            for north in (('n0', 'n1'), ('n1',)):
                with self.subTest(dead=dead, north=north):
                    self.reload(self.cluster(north=north))
                    self.tick(5)
                    after = self.who('South')
                    # The other spare one would have no state
                    self.assertEqual(before[dead], after.get(spare))
                    self.assertEqual(set(before) - {dead, 'n1'}, set(after) - {spare})
            # It is back: the spare one must save its retention first
            self.start(dead)
            self.reload(self.cluster(north=('n0', 'n1')))
            FakeDaemon.journal.clear()
            self.tick(5)
            self.assertEqual(before[dead], self.who()[dead])
            self.assertLess(FakeDaemon.journal.index((spare, 'wait_new_conf')),
                            FakeDaemon.journal.index((dead, 'put_conf')))
            self.assertEqual([], [name for name, path in FakeDaemon.journal
                                  if path == 'wait_new_conf' and name != spare])
            self.reload(self.cluster())
            self.tick(5)
            self.assertEqual(before, self.who())

    def test_after_two_failures(self):
        """A scheduler does the work of another one: it has the states, whatever its weight is"""
        weights = {'s1': 5}
        self.reload(self.cluster(weights=weights))
        self.restart_everything()
        before = self.who('South')
        self.assertEqual({'s1': 5, 's2': 1}, {name: len(before[name]) for name in before})
        self.kill('s2')
        self.tick(65)
        self.start('s2')
        self.tick(65)
        self.kill('s1')
        self.tick(65)
        running = self.who('South')
        self.assertEqual(before['s1'], running['s2'])
        for arbiter in ('arbiter-spare', 'arbiter-master'):
            with self.subTest(arbiter):
                self.reload(self.cluster(north=('n0', 'n1'), weights=weights), arbiter)
                self.tick(5)
                self.assertEqual(running, self.who('South'))

    def test_update_of_shinken(self):
        """The arbiter of an older version gave random numbers only. The ids are enough if the
        configuration is the same, whoever leads during the update"""
        before = self.who()
        self.kill('s1')
        self.tick(65)
        self.start('s1')
        running = self.who()
        for arbiter in ('arbiter-spare', 'arbiter-master'):
            for fake_daemon in self.daemons.values():
                fake_daemon.managed = {cfg_id: flavor % 1000000 + 1
                                       for cfg_id, flavor in fake_daemon.managed.items()}
            self.start_arbiter(arbiter)
            self.tick(5)
            with self.subTest(arbiter):
                self.assertEqual(running if arbiter == 'arbiter-spare' else before, self.who())


class TestSpareSchedulerOfSeveralRealms(FakeSatellitesTest):
    """It runs the configuration of one of them: another one must not take it"""

    realms = ('North', 'South')
    objects = (CONTACT + ARBITERS + SATELLITES
               + daemon('scheduler', 'scheduler-spare', 7768, spare=1)
               + 'define realm{\n realm_name All\n realm_members North,South\n default 1\n}\n'
               + ''.join('define realm{\n realm_name %s\n}\n' % name
                         + daemon('scheduler', 'scheduler-' + name, 7768, realm=name)
                         + 'define host{\n use gen-host\n host_name host-%s\n contacts admin\n'
                         ' realm %s\n}\n' % (name, name)
                         for name in realms))

    def conf_of(self, realm):
        conf, = self.arbiter_conf.realms.find_by_name(realm).confs
        return conf

    def test_both_schedulers_are_dead(self):
        self.tick(3)
        spare = self.daemons['scheduler-spare']
        for first, second in (self.realms, self.realms[::-1]):
            for arbiter in ('arbiter-master', 'arbiter-spare'):
                with self.subTest(arbiter, first=first):
                    self.kill('scheduler-' + first)
                    self.tick(70)
                    self.assertEqual([self.conf_of(first)], list(spare.managed))
                    self.kill('scheduler-' + second)
                    self.tick(70)
                    self.start_arbiter(arbiter)
                    self.tick(20)
                    self.assertEqual([self.conf_of(first)], list(spare.managed))
                    # The spare one is free as soon as the first one is back, and only then
                    self.start('scheduler-' + first)
                    self.tick(70)
                    self.assertEqual([self.conf_of(first)], list(spare.managed))
                    self.start_arbiter('arbiter-master')
                    self.tick(20)
                    self.assertEqual([self.conf_of(first)],
                                     list(self.daemons['scheduler-' + first].managed))
                    self.assertEqual([self.conf_of(second)], list(spare.managed))
                    self.start('scheduler-' + second)
                    self.start_arbiter('arbiter-master')
                    self.tick(20)
                    self.assertEqual({}, spare.managed)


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
                self.start_arbiter('arbiter-master')
                # It waits for the spare ones that this test has stopped before
                self.tick(4)
                managed = {0: self.link('scheduler-master').push_flavor}
                self.assertEqual((managed, {}), (master.managed, spare.managed))
                self.kill(master.name)
                self.tick(65)
                self.start(master.name)
                self.kill(spare.name)
                self.tick(65)
                self.assertEqual((managed, {}), (master.managed, spare.managed))

    def test_the_first_one_works_again(self):
        """It waits after its return, until its configuration is given again"""
        for event in (lambda: self.kill('scheduler-master'),
                      lambda: self.start_arbiter('arbiter-spare')):
            for kind in self.kinds:
                with self.subTest(kind):
                    self.setUp()
                    self.tick(2)
                    master, spare = self.daemons[kind + '-1'], self.daemons[kind + '-spare']
                    self.kill(master.name)
                    self.tick(65)
                    self.start(master.name)
                    self.tick(65)
                    self.assertEqual(({}, [0]), (master.managed, list(spare.managed)))
                    event()
                    self.tick(65)
                    self.assertEqual(([0], {}), (list(master.managed), spare.managed))

    def test_all_the_daemons_start_together(self):
        """A machine boots: a daemon opens its port two seconds after the arbiter. A spare one
        would keep its work until the next start of the arbiter"""
        for kind in self.kinds:
            with self.subTest(kind):
                self.setUp()
                self.kill(kind + '-1')
                self.tick(2)
                self.start(kind + '-1')
                self.tick()
                managed = {0: self.link('scheduler-master').push_flavor}
                self.assertEqual(managed, self.daemons[kind + '-1'].managed)
                # Each receiver has a configuration, even without scheduler
                self.assertEqual([], [conf for conf in self.daemons[kind + '-spare'].confs
                                      if conf['schedulers']])
                self.assertTrue(self.dispatcher.dispatch_ok)

    def test_one_that_does_not_start(self):
        for kind in self.kinds:
            with self.subTest(kind):
                self.setUp()
                self.kill(kind + '-1')
                self.assertLessEqual(self.tick_until(
                    lambda k=kind: self.daemons[k + '-spare'].managed, 10), 4)


class TestHostNamesOfReceivers(FakeSatellitesTest):
    """Without them, a receiver with direct_routing does not know where its commands go"""

    objects = (FakeSatellitesTest.objects
               + daemon('receiver', 'receiver-1', 7773, direct_routing=1)
               + daemon('receiver', 'receiver-2', 7773, direct_routing=1, spare=1))

    def setUp(self):
        super().setUp()
        self.receiver = self.daemons['receiver-1']
        self.names = []
        answer = self.receiver.answer

        def answer_names(path, args):
            answered = answer(path, args)
            if path == 'push_host_names':
                self.names.append((args['sched_id'], sorted(args['hnames'])))
            return answered
        self.receiver.answer = answer_names

    ALL = [(0, ['host-%d' % i for i in range(4)])]

    def test_nominal(self):
        self.tick(600)
        self.assertEqual(self.ALL, self.names)
        self.assertEqual(0, self.daemons['receiver-2'].count('push_host_names'))

    def test_failure(self):
        self.receiver.answers['push_host_names'] = HTTPException('error 500')
        self.tick(20)
        self.assertEqual(1, self.receiver.count('push_host_names'))
        self.assertEqual([], self.names)
        self.tick(300)
        self.assertLessEqual(self.receiver.count('push_host_names'), 6)
        self.assertTrue(self.link('receiver-1').alive)
        del self.receiver.answers['push_host_names']
        self.tick(60)
        self.assertEqual(self.ALL, self.names)

    def test_receiver_restarted_between_two_checks(self):
        """The arbiter does not see that it was dead, but it has no configuration any more"""
        self.tick(20)
        for managed in ({}, self.receiver.managed):
            self.names.clear()
            self.receiver.managed = managed
            self.receiver.got_conf = False
            self.tick(2)
            self.assertEqual(self.ALL, self.names)
            self.tick(300)
            self.assertEqual(self.ALL, self.names)

    def test_failover_to_the_spare_receiver(self):
        self.tick(5)
        self.kill('receiver-1')
        self.tick(70)
        self.assertEqual(1, self.daemons['receiver-2'].count('push_host_names'))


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
        self.assertEqual({'have_conf', 'do_not_run', 'ping', 'get_running_id', 'what_i_managed'},
                         set(requests))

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

    def test_broks_of_the_link_are_not_kept(self):
        """Nobody takes them"""
        for error in (None, REFUSED):
            self.spare.error = error
            self.tick(600)
            self.assertEqual([], self.link('arbiter-spare').broks)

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


class TestStart(FakeSatellitesTest):

    def test_all_the_daemons_start_together(self):
        """The nominal scheduler opens its port two seconds after the arbiter"""
        self.kill('scheduler-master')
        self.tick(2)
        self.start('scheduler-master')
        self.tick()
        self.assertEqual('scheduler-master', self.manager())
        self.assertEqual(0, len(self.daemons['scheduler-spare'].confs))

    def test_nominal_scheduler_that_does_not_start(self):
        self.kill('scheduler-master')
        self.assertLessEqual(self.tick_until(
            lambda: self.manager() == 'scheduler-spare', 10), 4)

    def test_nominal_scheduler_that_is_silent(self):
        self.daemons['scheduler-master'].error = TIMEOUT
        self.assertLessEqual(self.tick_until(
            lambda: self.manager() == 'scheduler-spare', 30), 10)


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


class TestSeveralConfigurations(FakeSatellitesTest):

    objects = (FakeSatellitesTest.objects + daemon('scheduler', 'scheduler-2', 7768)
               + daemon('broker', 'broker-2', 7772))

    def test_satellite_that_loses_one_configuration(self):
        """A broker did the job of the other one, then a new arbiter shares it again"""
        self.assertEqual([0, 1], sorted(self.arbiter_conf.confs))
        self.tick(3)
        brokers = [self.daemons[name] for name in ('broker-1', 'broker-2')]
        self.assertEqual([1, 1], [len(broker.managed) for broker in brokers])
        self.kill('broker-2')
        self.tick(70)
        self.assertEqual([2, 0], [len(broker.managed) for broker in brokers])
        self.start('broker-2')
        self.start_arbiter('arbiter-master')
        self.tick(3)
        self.assertEqual([1, 1], [len(broker.managed) for broker in brokers])
        self.assertNotEqual(*[list(broker.managed) for broker in brokers])
        # The arbiter does not wait for the next check of the broker to know it, and does
        # not ask it again
        self.assertEqual(brokers[0].managed, self.link('broker-1').managed_confs)
        self.assertEqual(1, brokers[0].count('remove_from_conf'))
        self.assertEqual(0, brokers[0].count('wait_new_conf'))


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
        for arbiter in ('arbiter-master', 'arbiter-spare'):
            for name, other in (('scheduler-2', 'scheduler-master'),
                                ('scheduler-master', 'scheduler-2')):
                with self.subTest(arbiter, dead=name):
                    alive = self.conf_of(other)
                    self.kill_scheduler(name)
                    self.start_arbiter(arbiter)
                    self.tick(130)
                    # The living one goes on with the same hosts
                    self.assertEqual([alive], list(self.daemons[other].managed))
                    self.assertEqual(alive, self.conf_of(other))
                    self.assertEqual({1 - alive: 0, alive: self.daemons[other].managed[alive]},
                                     self.broker.managed)
                    self.assertEqual(0, self.broker.count('remove_from_conf'))
                    self.assertEqual(0, self.broker.count('wait_new_conf'))
                    self.start(name)
                    self.tick(130)
                    self.assertEqual([1 - alive], list(self.daemons[name].managed))
                    self.assertEqual([alive], list(self.daemons[other].managed))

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
