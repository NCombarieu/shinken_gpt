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

"""The spare arbiter: it takes the configuration of its master, and its place."""

import pickle
import queue
import signal
import time
import unittest
from unittest import mock

from fake_satellites import (ARBITERS, CONTACT, HOSTS, REFUSED, SATELLITES, TIMEOUT,
                             FakeSatellitesTest, daemon)
from shinken_test import time_hacker

from shinken.daemons.arbiterdaemon import Arbiter
from shinken.external_command import ExternalCommand
from shinken.http_client import HTTPAbandoned, HTTPException, HTTPSecretRefused


class TestArbiterSpare(FakeSatellitesTest):

    def get_spare(self):
        spare = Arbiter([''], False, False, False, False, None, arb_name='arbiter-spare')
        # The daemon took the log lines for itself
        self.log.load_obj(self.sched)
        spare.me = self.link('arbiter-spare')
        spare.host, spare.port = spare.me.address, spare.me.port
        # What its modules give, a named pipe for example
        self.queue = queue.Queue()
        spare.modules_manager = mock.Mock(instances=[])
        spare.modules_manager.get_external_from_queues.return_value = [self.queue]
        return spare

    def test_configuration_of_the_master(self):
        spare = self.get_spare()
        self.assertFalse(spare.interface.have_conf(str(self.arbiter_conf.magic_hash)))
        spare.interface.put_conf(self.arbiter_conf.whole_conf_pack)
        self.assertFalse(spare.must_run)
        spare.setup_new_conf()
        self.assertIsNone(spare.new_conf)
        self.assertIs(spare.conf, spare.cur_conf)
        self.assertTrue(spare.interface.have_conf(str(self.arbiter_conf.magic_hash)))
        self.assertEqual(4, len(spare.conf.hosts))
        # It is still the spare, and knows itself among the arbiters of the master
        self.assertIs(spare.conf.arbiters.find_by_name('arbiter-spare'), spare.me)
        self.assertEqual(['arbiter-spare'], [arb.get_name() for arb in spare.conf.arbiters
                                             if arb.is_me('')])

    def test_who_is_the_spare(self):
        """Its own files can give it another address or another name"""
        for name, address, expected in (
                ('arbiter-spare', 'localhost', 'arbiter-spare'),
                ('old-name', 'arbiter-spare', 'arbiter-spare'),
                ('old-name', 'localhost', 'old-name')):
            with self.subTest(name=name, address=address):
                spare = self.get_spare()
                spare.host = address
                spare.interface.put_conf(self.arbiter_conf.whole_conf_pack)
                spare.me = mock.Mock(spare=True, get_name=lambda: name)
                spare.setup_new_conf()
                self.assertEqual(expected, spare.me.get_name())
                self.assertEqual([expected] if expected == 'arbiter-spare' else [], [
                    arb.get_name() for arb in spare.conf.arbiters if arb.is_me('')])

    def wait_master(self, spare, *events):
        """Run the wait loop of the spare. Each event is a function called after some seconds.
        Return the number of seconds before the end of the wait"""
        events = sorted(events, key=lambda event: event[0])
        start = time.time()

        def handle_requests(timeout, socks=None):
            time_hacker.time_warp(timeout)
            while events and time.time() - start >= events[0][0]:
                events.pop(0)[1]()
            if time.time() - start > 1000:
                spare.interrupted = True
            return 0, [], 0
        with mock.patch.object(spare, 'handleRequests', handle_requests):
            spare.wait_for_master_death()
        return round(time.time() - start)

    def get_waiting_spare(self):
        spare = self.get_spare()
        for arb in self.arbiter_conf.arbiters:
            arb.check_interval, arb.max_check_attempts = 10, 3
        spare.conf = self.arbiter_conf
        spare.interface.do_not_run()
        self.assertFalse(spare.must_run)
        return spare

    def test_master_that_never_speaks(self):
        spare = self.get_waiting_spare()
        self.assertEqual(30, self.wait_master(spare))
        self.assertTrue(spare.must_run)
        self.assertFalse(self.link('arbiter-master').alive)
        self.assertTrue(self.get_log_match('The arbiter arbiter-spare take the lead'))
        # It leads until the master is back
        self.wait_run(spare, turns=5)
        self.assertTrue(spare.must_run)
        self.wait_run(spare, turns=1, last=spare.interface.do_not_run)
        self.assertFalse(spare.must_run)

    def wait_run(self, spare, turns, last=None):
        """Run the main loop, stopped after some turns"""
        calls = []

        def handle_requests(timeout, socks=None):
            time_hacker.time_warp(timeout)
            calls.append(1)
            if len(calls) == turns:
                spare.interrupted = last is None
                if last:
                    last()
            return 0, [], 0
        with mock.patch.object(spare, 'handleRequests', handle_requests):
            spare.run()
        self.assertEqual(turns, len(calls))
        spare.interrupted = False

    def test_master_that_speaks(self):
        spare = self.get_waiting_spare()
        speaks = [(date, spare.interface.do_not_run) for date in range(10, 101, 10)]
        self.assertEqual(130, self.wait_master(spare, *speaks))

    def test_master_with_a_long_turn(self):
        """A daemon is slow to take its configuration, for example. The master does not call the
        spare in the meantime, but its HTTP server still answers"""
        spare = self.get_waiting_spare()
        # It comes from the master: its links were never used
        spare.interface.put_conf(self.arbiter_conf.whole_conf_pack)
        spare.setup_new_conf()
        for arb in spare.conf.arbiters:
            arb.check_interval, arb.max_check_attempts = 10, 3
        # The link was cut, and both arbiters led
        spare.patience = 4
        master = self.daemons['arbiter-master']
        master.answers['is_leading'] = True
        self.assertIn(self.wait_master(
            spare, (15, lambda: self.write('ENABLE_EVENT_HANDLERS')),
            (400, lambda: self.kill('arbiter-master')),
            (401, lambda: self.write('DISABLE_NOTIFICATIONS'))), range(401, 432))
        # Not at each turn: after 120 seconds, then each 30 seconds
        self.assertIn(master.count('is_leading'), range(9, 12))
        self.assertEqual(1, len(self.get_log_match(
            'WARNING.* has not called me for 120 seconds, but it answers that it leads')))
        # The command received while the master works is not for the spare
        self.assertEqual(['DISABLE_NOTIFICATIONS'], [
            c.cmd_line.partition(' ')[2] for c in spare.external_commands])

    def test_address_of_the_master(self):
        """The one that the spare uses for the daemons is maybe not the one of the others"""
        spare = self.get_waiting_spare()
        spare.me.satellitemap = {'arbiter-master': {'address': 'nat.example.com', 'port': 17770}}
        self.assertEqual(30, self.wait_master(spare))
        self.assertEqual(['is_leading'], self.daemons['nat.example.com'].calls)
        self.assertEqual([], self.daemons['arbiter-master'].calls)

    def test_master_that_does_not_lead_any_more(self):
        """Its main loop is stuck, it is an older version, its machine is lost or it refuses our
        secret"""
        for answer, expected in ((False, 30), (HTTPException('404'), 30), (TIMEOUT, 33),
                                 (HTTPSecretRefused('401'), 30)):
            with self.subTest(answer=answer):
                spare = self.get_waiting_spare()
                self.daemons['arbiter-master'].answers['is_leading'] = answer
                self.assertEqual(expected, self.wait_master(spare))
                self.assertTrue(spare.must_run)

    def test_master_that_calls_while_the_spare_asks(self):
        """It was only slow to answer"""
        spare = self.get_waiting_spare()
        master = self.daemons['arbiter-master']
        answer = master.answer

        def call(path, args):
            if path == 'is_leading' and master.count(path) == 0:
                spare.interface.do_not_run()
            return answer(path, args)
        master.answer = call
        self.assertAlmostEqual(30 + 30, self.wait_master(spare), delta=2)

    def test_signal_while_the_spare_asks(self):
        spare = self.get_waiting_spare()
        master = self.daemons['arbiter-master']

        def interrupt(path, args):
            spare.manage_signal(signal.SIGTERM, None)
            raise HTTPAbandoned('Callback aborted')
        master.answer = interrupt
        self.assertEqual(30, self.wait_master(spare))
        self.assertFalse(spare.must_run)

    def test_answer_of_the_master(self):
        master = Arbiter([''], False, False, False, False, None, arb_name='arbiter-master')
        spare = self.get_spare()
        master.is_master = True
        for arbiter in (master, spare):
            arbiter.handleRequests(0)
        self.assertTrue(master.interface.is_leading())
        # The main loop holds the lock during its turn
        self.assertFalse(master.interface.is_leading.need_lock)
        # A spare one that would ask itself: the address of the master is localhost
        self.assertFalse(spare.interface.is_leading())
        time_hacker.time_warp(170)
        self.assertTrue(master.interface.is_leading())
        time_hacker.time_warp(20)
        self.assertFalse(master.interface.is_leading())
        master.handleRequests(0)
        self.assertTrue(master.interface.is_leading())
        master.manage_signal(signal.SIGTERM, None)
        self.assertFalse(master.interface.is_leading())

    def get_master(self):
        master = Arbiter([''], False, False, False, False, None, arb_name='arbiter-master')
        self.log.load_obj(self.sched)
        master.is_master = True
        master.conf = self.arbiter_conf
        master.dispatcher = self.dispatcher

        def leads():
            # Its main loop is not stuck
            master.handleRequests(0)
            return master.interface.is_leading()
        return leads

    def test_master_that_does_not_reach_the_schedulers(self):
        """A firewall, no DNS, or another secret. The spare arbiter maybe reaches them"""
        leads = self.get_master()
        # Not checked yet
        self.assertTrue(leads())
        self.tick(3)
        self.assertTrue(leads())
        self.daemons['scheduler-master'].error = TIMEOUT
        self.tick(65)
        self.assertTrue(self.link('scheduler-master').alive)
        # Another one can take its place
        self.assertTrue(leads())
        self.daemons['scheduler-spare'].refuses_secret = True
        self.tick(65)
        self.assertFalse(leads())
        self.daemons['scheduler-master'].error = None
        self.tick(65)
        self.assertTrue(leads())
        # The one that takes the configuration of a dead one is needed too
        self.daemons['scheduler-spare'].refuses_secret = False
        self.kill('scheduler-master')
        self.tick(65)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertTrue(leads())
        self.kill('scheduler-spare')
        self.tick(65)
        self.assertFalse(leads())

    def test_master_that_gives_a_configuration(self):
        """The scheduler takes it for two minutes, and nobody has it in the meantime"""
        leads = self.get_master()
        answers = []
        for name in ('scheduler-master', 'scheduler-spare'):
            def answer(path, args, real=self.daemons[name].answer):
                if path == 'put_conf':
                    answers.append(leads())
                return real(path, args)
            self.daemons[name].answer = answer
        self.tick(3)
        self.kill('scheduler-master')
        self.tick(65)
        self.assertEqual('scheduler-spare', self.manager())
        self.assertEqual([True, True], answers)

    def test_spare_that_was_frozen(self):
        """With its machine for example. It could not hear the master, that works"""
        for freeze in (10, 29, 45, 600):
            for back in (1, 25):
                with self.subTest(freeze=freeze, back=back):
                    spare = self.get_waiting_spare()
                    wakes_up = 20 + freeze
                    speaks = [(date, spare.interface.do_not_run)
                              for date in (*range(1, 20), wakes_up + back, wakes_up + back + 20)]
                    self.assertAlmostEqual(wakes_up + back + 20 + 30, self.wait_master(
                        spare, (20, lambda f=freeze: time_hacker.time_warp(f)), *speaks), delta=2)

    def test_master_that_dies_while_the_spare_is_frozen(self):
        spare = self.get_waiting_spare()

        def wake_up():
            time_hacker.time_warp(100)
            # Its last request was in the queue
            spare.interface.do_not_run()
        for event in (wake_up, lambda: time_hacker.time_warp(100)):
            self.assertAlmostEqual(20 + 100 + 30, self.wait_master(
                spare, (19, spare.interface.do_not_run), (20, event)), delta=2)

    def test_slow_machine(self):
        """It can still replace the master"""
        spare = self.get_waiting_spare()
        slow = [(date, lambda: time_hacker.time_warp(2)) for date in range(0, 600, 4)]
        self.assertLessEqual(self.wait_master(spare, *slow), 95)

    def write(self, *commands):
        for command in commands:
            self.queue.put(ExternalCommand('[%d] %s' % (time.time(), command)))

    def test_commands_received_while_the_master_works(self):
        """They would be run at its death, maybe months later"""
        spare = self.get_waiting_spare()
        speaks = [(date, spare.interface.do_not_run) for date in range(1, 100)]
        writes = [(date, lambda: self.write('DISABLE_NOTIFICATIONS')) for date in range(5, 90)]
        self.wait_master(spare, *speaks, *writes)
        self.assertTrue(spare.must_run)
        self.assertEqual([], spare.external_commands)
        self.assertTrue(self.queue.empty())
        self.assertEqual(1, len(self.get_log_match(
            'WARNING.* I am the spare arbiter and the master works: I drop')))

    def test_commands_received_after_the_death_of_the_master(self):
        """The sender already uses the spare arbiter, that will lead in some seconds"""
        for freeze in (0, 45):
            with self.subTest(freeze=freeze):
                spare = self.get_waiting_spare()
                sent = ['DISABLE_HOST_CHECK;host-%d' % i for i in range(3)]
                self.wait_master(spare, (5, lambda: self.write('DISABLE_NOTIFICATIONS')),
                                 (10, spare.interface.do_not_run),
                                 *((12 + i, lambda c=command: self.write(c))
                                   for i, command in enumerate(sent)),
                                 (20, lambda f=freeze: time_hacker.time_warp(f)))
                self.assertEqual(sent, [c.cmd_line.partition(' ')[2]
                                        for c in spare.external_commands])
                self.wait_run(spare, turns=5)
                self.assertEqual([], spare.external_commands)
                calls = self.daemons['scheduler-master'].commands
                self.assertEqual(sent, [c.partition(' ')[2] for c in calls])
                calls.clear()

    def test_commands_when_the_master_is_back_at_once(self):
        """The spare arbiter took the lead, and stops before it gave the configurations. They
        still run, so the schedulers can take the commands"""
        sched = self.daemons['scheduler-master']
        poller = self.daemons['poller-1']
        for wait in ('checks', 'daemon that starts', 'other arbiter'):
            with self.subTest(wait):
                spare = self.get_waiting_spare()
                sched.managed = {0: 12}
                sent = ['DISABLE_NOTIFICATIONS', 'DISABLE_HOST_CHECK;host-0']
                self.wait_master(spare, (20, lambda c=sent: self.write(*c)))
                self.assertEqual(2, len(spare.external_commands))

                def master_is_back(path, args, real=poller.answer):
                    spare.interface.do_not_run()
                    return real(path, args)
                if wait == 'checks':
                    with mock.patch.object(poller, 'answer', master_is_back):
                        spare.run()
                elif wait == 'daemon that starts':
                    poller.error = REFUSED
                    self.wait_run(spare, turns=2, last=spare.interface.do_not_run)
                    poller.error = None
                else:
                    self.link('scheduler-master').check_interval = 1

                    def master_gives():
                        sched.managed = {0: 13}
                        self.write(*sent)
                    self.wait_run(spare, turns=5, last=master_gives)
                    sent *= 2
                self.assertFalse(spare.must_run)
                self.assertEqual(sent, [c.partition(' ')[2] for c in sched.commands])
                self.assert_no_log_match('lost')
                sched.commands.clear()

    def test_too_many_commands(self):
        """The master does not speak to it for a long time, but leads: see patience"""
        spare = self.get_waiting_spare()
        with mock.patch.object(Arbiter, 'MAX_WAITING_COMMANDS', 10):
            self.wait_master(spare, (5, lambda: self.write(*['DISABLE_NOTIFICATIONS'] * 50)))
        self.assertEqual(10, len(spare.external_commands))

    def test_configuration_of_an_older_master(self):
        """The machines are upgraded one after the other, the one of the spare arbiter first. Then
        the master stops. Its version did not write these attributes"""
        for cfg in self.arbiter_conf.confs.values():
            del cfg.external_commands, cfg.commands_batch
        pack = pickle.dumps(self.arbiter_conf)
        spare = self.get_waiting_spare()
        self.wait_master(spare, (5, lambda: spare.interface.put_conf(pack)),
                         (6, spare.interface.do_not_run),
                         (10, lambda: self.write('DISABLE_NOTIFICATIONS')))
        self.wait_run(spare, turns=5)
        sched = self.daemons['scheduler-master']
        self.assertEqual(1, len(sched.confs))
        self.assertEqual(['DISABLE_NOTIFICATIONS'],
                         [c.partition(' ')[2] for c in sched.commands])

    def test_delays_of_the_new_configuration(self):
        for arb in self.arbiter_conf.arbiters:
            arb.check_interval = 60
        pack = pickle.dumps(self.arbiter_conf)
        spare = self.get_waiting_spare()
        self.assertEqual(200, self.wait_master(
            spare, (20, lambda: spare.interface.put_conf(pack)), (20, spare.interface.do_not_run)))

    def test_signal_while_waiting(self):
        spare = self.get_waiting_spare()
        self.assertEqual(7, self.wait_master(
            spare, (7, lambda: spare.manage_signal(signal.SIGTERM, None))))
        self.assertFalse(spare.must_run)

    def test_the_master_leads_without_speaking(self):
        """Only the link between the arbiters is cut: they do not fight for the schedulers"""
        spare = self.get_waiting_spare()
        self.link('scheduler-master').check_interval = 5
        sched = self.daemons['scheduler-master']

        def handle_requests(timeout, socks=None):
            time_hacker.time_warp(timeout)
            turns.append(len(sched.confs))
            if len(turns) == 10:
                # A restart: it is not the work of another arbiter
                sched.managed = {}
            elif len(turns) == 30:
                sched.managed = {0: -1}
            self.assertLess(len(turns), 100)
            return 0, [], 0

        for expected in (30, 60, 120, 240, 300, 300):
            self.assertEqual(expected, self.wait_master(spare))
            turns = []
            nb_confs = len(sched.confs)
            with mock.patch.object(spare, 'handleRequests', handle_requests):
                spare.run()
            self.assertFalse(spare.must_run)
            self.assertIn(len(turns), range(30, 37))
            self.assertEqual(nb_confs + 2, turns[29])
            self.assertEqual(nb_confs + 2, len(sched.confs))
            self.assert_any_log_match('ERROR.*Another arbiter gives configurations too')
            self.clear_logs()
        # The link is repaired, then the master dies
        self.assertEqual(40, self.wait_master(spare, (10, spare.interface.do_not_run)))

    def test_the_master_is_back_during_the_checks(self):
        """They are long if some daemons are silent"""
        spare = self.get_waiting_spare()
        self.link('scheduler-master').check_interval = 5
        sched = self.daemons['scheduler-master']
        spare.modules_manager = mock.Mock(instances=[])
        spare.modules_manager.get_external_from_queues.return_value = []
        spare.must_run = True
        answer = sched.answer

        def master_is_back(path, args):
            if len(turns) == 10 and path == 'ping':
                spare.interface.do_not_run()
                sched.managed = {0: -1}
            return answer(path, args)

        def handle_requests(timeout, socks=None):
            time_hacker.time_warp(timeout)
            turns.append(1)
            self.assertLess(len(turns), 20)
            # The check of the scheduler is late
            self.link('scheduler-master').last_check = 1 if len(turns) == 10 else time.time()
            return 0, [], 0
        turns = []
        sched.answer = master_is_back
        with mock.patch.object(spare, 'handleRequests', handle_requests):
            spare.run()
        self.assertEqual({0: -1}, sched.managed)
        self.assertEqual(1, len(sched.confs))
        self.assert_no_log_match('Another arbiter')

    def test_the_master_is_back_during_the_first_checks(self):
        """The spare arbiter takes the lead, and gave nothing yet"""
        spare = self.get_waiting_spare()
        spare.must_run = True
        sched = self.daemons['scheduler-master']
        sched.managed = {0: 12}
        poller = self.daemons['poller-1']
        answer = poller.answer

        def master_is_back(path, args):
            spare.interface.do_not_run()
            return answer(path, args)
        poller.answer = master_is_back
        spare.run()
        self.assertFalse(spare.must_run)
        self.assertEqual([], [name for name, daemon in self.daemons.items() if daemon.confs])
        self.assertEqual({0: 12}, sched.managed)

    def test_time_of_the_system_changes(self):
        """The master did not stop to speak"""
        spare = self.get_waiting_spare()
        clock = time.monotonic
        with mock.patch('time.monotonic', lambda: clock() - self.shift):
            self.shift = 0

            def set_time():
                self.shift = 600
                time_hacker.time_warp(600)
            self.assertEqual(630, self.wait_master(spare, (20, set_time)))


class MasterAndSpare(FakeSatellitesTest):
    """The main loop of the master, and a spare arbiter that waits. It asks when it has not heard
    the master for 30 seconds"""

    def setUp(self):
        super().setUp()
        for link in self.links():
            link.check_interval, link.max_check_attempts = 10, 3
        self.master = Arbiter([''], False, False, False, False, None, arb_name='arbiter-master')
        self.log.load_obj(self.sched)
        self.master.is_master = True
        self.master.conf = self.arbiter_conf
        self.master.modules_manager = mock.Mock(instances=[])
        self.master.modules_manager.get_external_from_queues.return_value = []
        # The last time when the spare arbiter heard the master or asked, the last call of the
        # master, and what the spare arbiter knew each time it asked: does the master lead?
        self.heard = time.time()
        self.called = 0
        self.answers = []
        self.slow_down('arbiter-spare', 0)

    def wait(self, seconds):
        for _ in range(seconds):
            time_hacker.time_warp(1)
            if time.time() - self.heard > 30:
                heard, self.heard = self.heard, time.time()
                leads = self.master.interface.is_leading()
                # As the real one: it goes on waiting if it is called in the meantime
                self.answers.append(leads or self.called > heard)

    def slow_down(self, name, seconds, slow_path=None, error=None):
        """This daemon needs some seconds for this request, or for all of them"""
        real = self.daemons[name].answer

        def answer(path, args):
            if slow_path in (None, path):
                self.wait(seconds)
            if error:
                raise error
            result = real(path, args)
            if path == 'do_not_run':
                self.called = self.heard = time.time()
            return result
        self.daemons[name].answer = answer

    def run_master(self, turns, events):
        """Run the main loop. Turn -> the function that is called before it"""
        done = []
        handle_requests = self.master.handleRequests

        def wait_requests(timeout, socks=None):
            self.wait(1)
            done.append(1)
            if len(done) in events:
                events[len(done)]()
            self.master.interrupted = len(done) == turns
            return handle_requests(0)
        with mock.patch.object(self.master, 'handleRequests', wait_requests):
            self.master.run()


class TestLongTurnOfTheMaster(MasterAndSpare):
    """scheduler-1 takes its configuration slowly. The scheduler of another site has been lost for
    days, and nobody can replace it: this is not a reason for the spare arbiter to lead"""

    objects = (HOSTS + CONTACT + ARBITERS + SATELLITES + daemon('scheduler', 'scheduler-1', 7768)
               + daemon('scheduler', 'scheduler-2', 7768, realm='Site2') + '''
define realm{
    realm_name      All
    realm_members   Site2
    default         1
}
define realm{
    realm_name      Site2
}
define host{
    use             gen-host
    host_name       far
    realm           Site2
}
''')

    def setUp(self):
        super().setUp()
        self.slow_down('scheduler-2', 3, error=TIMEOUT)

    def restart_scheduler(self):
        self.daemons['scheduler-1'].managed = {}
        self.link('scheduler-1').last_check = 1

    def run_with_a_restart(self, turns=40, restart=20, events={}):
        """scheduler-1 restarts: it needs its configuration again"""
        self.run_master(turns, {restart: self.restart_scheduler, **events})
        self.assertEqual(2, len(self.daemons['scheduler-1'].confs))

    def test_slow_scheduler(self):
        """The delay of the spare arbiter can also end just after the long turn: the master checks
        the daemons again before it calls it"""
        for seconds in (*range(26, 33), 50, 100):
            with self.subTest(seconds=seconds):
                self.setUp()
                self.slow_down('scheduler-1', seconds, 'put_conf')
                self.run_with_a_restart()
                self.assertEqual({True}, set(self.answers))

    def test_slow_spare_arbiter(self):
        """It gets the new configuration after the reload of the master"""
        self.heard -= 20
        self.slow_down('arbiter-spare', 20, 'put_conf')
        self.run_with_a_restart()
        self.assertEqual({True}, set(self.answers))

    def test_spare_arbiter_that_the_master_does_not_reach(self):
        """The master is maybe cut from scheduler-2 too"""
        self.slow_down('arbiter-spare', 3, error=TIMEOUT)
        self.run_with_a_restart()
        self.assertFalse(self.answers[0])

    def test_wrong_address_of_the_spare_arbiter(self):
        """Another daemon takes its calls, the master itself for example"""
        self.link('arbiter-master').satellitemap = {
            'arbiter-spare': {'address': 'arbiter-master'}}
        self.run_with_a_restart()
        self.assertEqual({False}, set(self.answers))

    def test_request_that_is_lost(self):
        """The spare arbiter misses one call, then the long turn begins at once, or a little later:
        the master lets it rest first"""
        for gap in (0, 1, 2, 5, 10, 14, 20):
            for seconds in (25, 40, 90):
                with self.subTest(gap=gap, seconds=seconds):
                    self.setUp()
                    self.link('arbiter-spare').check_interval = 60
                    self.slow_down('scheduler-1', seconds, 'put_conf')
                    spare = self.daemons['arbiter-spare']
                    real = spare.answer

                    def lost_once(path, args):
                        spare.answer = real
                        self.wait(3)
                        raise TIMEOUT
                    self.run_with_a_restart(60, 21 + gap, {
                        20: lambda: setattr(spare, 'answer', lost_once)})
                    self.assertLessEqual(set(self.answers), {True})

    def test_spare_arbiter_that_is_back(self):
        """Its machine was off for some minutes. The master only tests it each minute, and the
        spare arbiter asks before the next test"""
        for error in (REFUSED, TIMEOUT):
            for start in range(200, 270, 9):
                with self.subTest(error=error, start=start):
                    self.setUp()
                    self.link('arbiter-spare').check_interval = 60
                    spare = self.daemons['arbiter-spare']
                    spare.error = error
                    # Nobody asks for now
                    self.heard = float('inf')

                    def is_back():
                        self.assertFalse(self.link('arbiter-spare').alive)
                        spare.error = None
                        self.heard = time.time()
                    self.run_master(start + 100, {start: is_back})
                    self.assertTrue(self.link('arbiter-spare').alive)
                    self.assertLessEqual(set(self.answers), {True})


class TestConnectionsThatStayOpen(MasterAndSpare):
    """A new rule of a firewall, or the end of the DNS: the master can not open a new connection to
    the other machine, but the ones that are open go on"""

    def no_answer(self, path, args={}, wait='short'):
        self.wait(3)
        raise TIMEOUT

    def cut(self):
        connect = self.connect
        blocked = mock.Mock(get=self.no_answer, post=self.no_answer)
        self.connect = lambda address, **options: (
            blocked if address.endswith('-spare') else connect(address, **options))
        # The requests with data have their own connection
        self.daemons['scheduler-spare'].post = self.no_answer

    def test_the_spare_arbiter_leads(self):
        """If the master has no scheduler any more, after a minute"""
        def kill():
            # Until then the master has all that it needs, and the spare arbiter hears it
            self.assertLess(time.time() - self.called, 3)
            self.assertEqual([], self.answers)
            self.kill('scheduler-master')
            self.killed = time.time()
        self.run_master(100, {20: self.cut, 60: kill})
        self.assertEqual({False}, set(self.answers))
        self.assertLess(self.called - self.killed, 30)

    def test_new_connections(self):
        """One per turn, only while some hosts have no scheduler"""
        self.connect = mock.Mock(side_effect=self.connect)

        def count(expected=None):
            nb_calls = len([call for call in self.connect.mock_calls
                            if call[2]['address'] == 'arbiter-spare'])
            self.connect.reset_mock()
            self.assertIn(expected, (nb_calls, None))
        self.run_master(100, {
            50: lambda: count(1), 51: lambda: self.kill('scheduler-spare'),
            71: lambda: (count(0), self.kill('scheduler-master')),
            85: count, 95: lambda: (count(10), self.start('scheduler-master')),
            97: count, 99: lambda: count(0)})
        self.assertEqual([], self.answers)


if __name__ == '__main__':
    unittest.main()
