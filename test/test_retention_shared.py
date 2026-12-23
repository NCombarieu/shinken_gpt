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

"""Several schedulers save their states in the same retention file."""

import errno
import fcntl
import multiprocessing
import os
import pickle
import shutil
import signal
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest import mock

from fake_satellites import (ARBITERS, CONTACT, HOSTS, SATELLITES, FakeSatellitesTest,
                             daemon)
from shinken_test import time_hacker, unittest
from test_mod_retention_pickle import MODULES_DIR, make_module, retention_mod

from shinken.comment import Comment
from shinken.daemons.schedulerdaemon import Shinken

DAY = 86400


class FakeScheduler:
    """A scheduler that has just received its configuration, with the states that the test gives,
    and its module."""

    def __init__(self, path, hosts, schedulers=2, spares=0):
        self.module = make_module(path)
        self.conf = SimpleNamespace(nb_instances=schedulers, nb_schedulers=schedulers + spares)
        self.sched_daemon = SimpleNamespace(cur_conf=self.conf)
        self.must_run = True
        self.hosts = [SimpleNamespace(host_name=name) for name in hosts]
        self.program = {}
        self.change('new')

    def change(self, state):
        self.states = {host.host_name: state for host in self.hosts}
        self.contact = state

    def get_retention_data(self):
        return {'hosts': {name: {'state': state} for name, state in self.states.items()},
                'services': {(name, 'ping'): {'state': state}
                             for name, state in self.states.items()},
                'contacts': {'admin': {'state': self.contact}}, 'program': self.program}

    def restore_retention_data(self, data):
        for host in self.hosts:
            name = host.host_name
            self.states[name] = data['hosts'].get(name, {}).get('state')
            service = data['services'].get((name, 'ping'), {}).get('state')
            assert service == self.states[name]
        self.contact = data['contacts']['admin']['state']

    def save(self):
        assert self.module.update_retention_objects(self)

    def load(self):
        return self.module.hook_load_retention(self)

    def give_back(self):
        """The arbiter asks to wait for a new configuration"""
        self.must_run, self.sched_daemon.cur_conf = False, None
        self.save()


def save_in_a_loop(path, number, rounds, barrier):
    sched = FakeScheduler(path, ['h%d' % number, 'g%d' % number], schedulers=4)
    for state in range(rounds):
        sched.change(state)
        barrier.wait()  # all together
        sched.save()
        barrier.wait()  # let the test look at the file


class TestSharedRetentionFile(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir, ignore_errors=True)
        self.path = os.path.join(self.tmpdir, 'retention.dat')
        for name, value in {'MOVE_DELAY': 0, 'LOCK_TIMEOUT': 10}.items():
            patcher = mock.patch.object(retention_mod, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(retention_mod, 'logger')
        self.logger = patcher.start()
        self.addCleanup(patcher.stop)

    def content(self):
        with open(self.path, 'rb') as handle:
            return pickle.load(handle)

    def states(self):
        """What the file has: the state of each host, checked with its service."""
        content = self.content()
        states = {name: host['state'] for name, host in content['hosts'].items()}
        self.assertEqual(states, {name: service['state'] for (name, _), service
                                  in content['services'].items()})
        return states

    @staticmethod
    def days_ago(days):
        date = time.time() - days * DAY
        return mock.patch.object(retention_mod.time, 'time', lambda: date)

    def warnings(self):
        return [call.args[0] % call.args[1:] for call in self.logger.warning.call_args_list]

    # ------------------------------------------------------------------ who saves what
    def test_each_scheduler_keeps_the_hosts_of_the_others(self):
        one, two = FakeScheduler(self.path, ['a', 'b']), FakeScheduler(self.path, ['c'])
        one.save()
        two.save()
        self.assertEqual({'a': 'new', 'b': 'new', 'c': 'new'}, self.states())
        one.change('changed')
        one.save()
        self.assertEqual({'a': 'changed', 'b': 'changed', 'c': 'new'}, self.states())
        # The next ones, and the next start of the first one
        for sched in one, two:
            sched.change(None)
            self.assertTrue(sched.load())
        self.assertEqual({'a': 'changed', 'b': 'changed'}, one.states)
        self.assertEqual({'c': 'new'}, two.states)
        self.assertEqual([], self.warnings())

    def test_single_scheduler(self):
        """The usual case: the file only has what the scheduler saves, there is no lock."""
        FakeScheduler(self.path, ['removed', 'b']).save()
        sched = FakeScheduler(self.path, ['a', 'b'], schedulers=1)
        with mock.patch.object(sched.module, 'read_retention_file') as read:
            sched.save()
        read.assert_not_called()
        self.assertEqual(sched.get_retention_data(), self.content())
        os.unlink(self.path + '.lock')
        sched.save()
        self.assertTrue(sched.load())
        self.assertEqual({'retention.dat', 'retention.dat.bak'}, set(os.listdir(self.tmpdir)))

    def test_unknown_number_of_schedulers(self):
        """Another daemon, or an arbiter of an older version: as before"""
        sched = FakeScheduler(self.path, ['a'])
        sched.save()
        sched = FakeScheduler(self.path, ['b'])
        del sched.conf.nb_instances, sched.conf.nb_schedulers
        sched.save()
        del sched.conf, sched.sched_daemon, sched.must_run
        sched.save()
        self.assertEqual(sched.get_retention_data(), self.content())

    def test_schedulers_that_stop_together(self):
        """In processes, like the daemons, then in threads"""
        rounds, count = 25, 4
        fork = multiprocessing.get_context('fork')
        for make, make_barrier in ((fork.Process, fork.Barrier),
                                   (threading.Thread, threading.Barrier)):
            barrier = make_barrier(count + 1, timeout=30)
            writers = [make(target=save_in_a_loop, args=(self.path, number, rounds, barrier))
                       for number in range(count)]
            for writer in writers:
                writer.start()
            for state in range(rounds):
                barrier.wait()
                barrier.wait()
                self.assertEqual({name + str(number): state for name in 'gh'
                                  for number in range(count)}, self.states())
            for writer in writers:
                writer.join()
        self.assertEqual({'retention.dat', 'retention.dat.bak', 'retention.dat.lock'},
                         set(os.listdir(self.tmpdir)))

    def test_spare_of_several_schedulers(self):
        """It finds the states of the one that it replaces, and gives them back"""
        one, two = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        one.save()
        two.save()
        spare = FakeScheduler(self.path, ['a'])
        self.assertTrue(spare.load())
        self.assertEqual({'a': 'new'}, spare.states)
        spare.change('by the spare')
        two.save()
        spare.give_back()
        self.assertTrue(one.load())
        self.assertEqual({'a': 'by the spare'}, one.states)
        self.assertEqual({'a': 'by the spare', 'b': 'new'}, self.states())

    def test_older_versions_read_the_file(self):
        """They ignore the name of the savers, and read protocol 2"""
        FakeScheduler(self.path, ['a']).save()
        FakeScheduler(self.path, ['b']).save()
        content = self.content()
        self.assertEqual({'a', 'b'}, set(content.pop('savers')))
        self.assertEqual({'hosts', 'services', 'contacts', 'program'}, set(content))
        self.assertEqual({'state': 'new'}, content['hosts']['a'])
        with open(self.path, 'rb') as handle:
            self.assertEqual(b'\x80\x02', handle.read(2))
        # One of them writes it again
        with open(self.path, 'wb') as handle:
            del content['contacts'], content['program']
            pickle.dump(content, handle, 2)
        FakeScheduler(self.path, ['b']).save()
        self.assertEqual({'a': 'new', 'b': 'new'}, self.states())

    # ------------------------------------------------------------------ what is forgotten
    def test_removed_host(self):
        """Nobody saves it any more: its states do not stay for ever"""
        with self.days_ago(4):
            FakeScheduler(self.path, ['a', 'removed']).save()
        one, two = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        # Not for the other scheduler, that is maybe only stopped
        for sched in one, two, one:
            sched.save()
            self.assertIn('removed', self.states())
        # 7 days after the last save of its scheduler, however often the others save
        with self.days_ago(-2.9):
            two.save()
            two.save()
        self.assertEqual({'a', 'b', 'removed'}, set(self.states()))
        for _ in range(2):
            with self.days_ago(-3.1):
                two.save()
        self.assertEqual({'a', 'b'}, set(self.states()))

    def test_long_stop(self):
        """Everything was stopped for a month, or the file comes from an old backup"""
        with self.days_ago(30):
            for name in 'a', 'b':
                FakeScheduler(self.path, [name]).save()
        # The first one that starts already saves its states before the other one starts
        one, two = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        one.load()
        one.save()
        two.load()
        self.assertEqual({'b': 'new'}, two.states)

    def test_wrong_clock(self):
        """A scheduler saved its states a year ahead, before its machine got the right time"""
        one, two = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        with self.days_ago(-365):
            two.save()
        for sched in one, two, one, two:
            sched.save()
            self.assertEqual({'a', 'b'}, set(self.states()))

    def test_removed_service(self):
        """Its host is still there: forget it at once"""
        sched = FakeScheduler(self.path, ['a'])
        data = sched.get_retention_data()
        data['services'][('a', 'removed')] = {}
        with mock.patch.object(sched, 'get_retention_data', return_value=data):
            sched.save()
        self.assertIn(('a', 'removed'), self.content()['services'])
        sched.save()
        self.assertEqual([('a', 'ping')], list(self.content()['services']))

    # ------------------------------------------------------------------ same hosts
    def replace(self, schedulers):
        """A scheduler does not answer, frozen or cut from the arbiter: a spare one has its hosts"""
        master = FakeScheduler(self.path, ['a', 'b'], schedulers, spares=1)
        master.save()
        spare = FakeScheduler(self.path, ['a', 'b'], schedulers, spares=1)
        spare.load()
        spare.change('by the spare')
        spare.program = {'enable_notifications': False}
        if schedulers == 2:
            other = FakeScheduler(self.path, ['c'], schedulers, spares=1)
            other.save()
        master.change('by the master')
        return master, spare

    def assert_saved(self, state):
        content = self.content()
        self.assertEqual({state}, {self.states()[name] for name in 'ab'})
        self.assertEqual({'state': state}, content['contacts']['admin'])
        self.assertEqual({'enable_notifications': False} if state == 'by the spare' else {},
                         content['program'])
        self.assertEqual('c' in content['hosts'], len(content['hosts']) == 3)

    def test_scheduler_with_old_states(self):
        """The spare one works. The first one stops, or is told to wait: its states are old"""
        for schedulers in 1, 2:
            for end in 'give back', 'stop', 'save':
                with self.subTest(end, schedulers=schedulers):
                    master, spare = self.replace(schedulers)
                    spare.save()
                    if end == 'give back':
                        master.give_back()
                    else:
                        master.must_run = end == 'save'
                        master.save()
                    self.assert_saved('by the spare')
                    self.assertIn('received 2 of my 2 hosts after me', str(
                        [call.args[0] % call.args[1:] for call in self.logger.info.call_args_list]))
                    self.logger.info.reset_mock()
                    # And so on
                    for state in 'newer', 'last':
                        spare.change(state)
                        spare.save()
                        if end == 'save':
                            master.save()
                        self.assertEqual({state}, {self.states()[name] for name in 'ab'})

    def test_spare_that_gives_the_work_back(self):
        """The first one saved its states meanwhile. An administrator stops it when he wants to
        keep the ones of the spare one: see doc/exploitation/15-haute-disponibilite.md"""
        for schedulers in 1, 2:
            for saved in False, True:
                with self.subTest(schedulers=schedulers, saved=saved):
                    master, spare = self.replace(schedulers)
                    if saved:
                        spare.save()
                    master.must_run = False
                    master.save()
                    spare.give_back()
                    self.assert_saved('by the spare')
                    # The first one starts again
                    master = FakeScheduler(self.path, ['a', 'b'], schedulers, spares=1)
                    master.load()
                    self.assertEqual({'by the spare'}, set(master.states.values()))
                    master.change('by the master')
                    master.save()
                    self.assert_saved('by the master')

    def test_first_scheduler_that_goes_on(self):
        """The network is back, the arbiter prefers the scheduler that did not stop"""
        for schedulers in 1, 2:
            with self.subTest(schedulers=schedulers):
                master, spare = self.replace(schedulers)
                spare.save()
                spare.give_back()
                master.save()
                self.assert_saved('by the master')

    def test_spare_that_was_killed(self):
        """Nobody told the first scheduler that it is alone again: it sees it"""
        for schedulers in 1, 2:
            with self.subTest(schedulers=schedulers):
                master, spare = self.replace(schedulers)
                spare.save()
                master.save()
                self.assert_saved('by the spare')
                master.save()
                self.assert_saved('by the master')

    def test_host_that_left_a_scheduler(self):
        """Its last save comes late: the other one already saved what it did with this host"""
        old = FakeScheduler(self.path, ['a', 'b'])
        new = FakeScheduler(self.path, ['b'])
        new.change('newer')
        new.save()
        old.save()
        self.assertEqual({'a': 'new', 'b': 'newer'}, self.states())

    # ------------------------------------------------------------------ moved hosts
    def test_host_that_moves(self):
        """All the schedulers get their new configurations at the same time"""
        one = FakeScheduler(self.path, ['a', 'b'])
        one.save()
        one.change('last')
        two = FakeScheduler(self.path, ['b'])
        # It is another process
        with mock.patch.object(retention_mod.PickleRetentionFile, 'saved_hosts', {}), \
                mock.patch.object(retention_mod.time, 'sleep', side_effect=lambda _: one.save()):
            two.load()
        self.assertEqual({'b': 'last'}, two.states)
        # Its own hosts: it has just saved them, no need to wait
        two.save()
        two.module = make_module(self.path)
        with mock.patch.object(retention_mod.time, 'sleep') as sleep:
            two.load()
            two.conf.nb_instances = 1
            two.hosts.append(SimpleNamespace(host_name='other'))
            two.load()
            sleep.assert_not_called()

    # ------------------------------------------------------------------ problems of files
    def test_damaged_file(self):
        """A save must not lose the states of the others because it cannot read them"""
        one, two = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        one.save()
        two.save()
        two.save()
        with open(self.path, 'r+b') as handle:
            handle.truncate(20)
        one.change('changed')
        one.save()
        self.assertEqual({'a': 'changed', 'b': 'new'}, self.states())
        self.assertEqual(1, len([name for name in os.listdir(self.tmpdir) if 'corrupt' in name]))
        for path in self.path, self.path + '.bak':
            with open(path, 'wb') as handle:
                handle.write(b'broken')
        one.save()
        self.assertEqual({'a': 'changed'}, self.states())
        self.assertEqual(0o600, os.stat(self.path).st_mode & 0o777)

    def test_strange_file(self):
        """Its content cannot be merged: this must not prevent a scheduler from saving"""
        for key, value in {'savers': 3, 'services': {7: {}}}.items():
            with self.subTest(key), open(self.path, 'wb') as handle:
                pickle.dump({'hosts': {'b': {}}, 'services': {}, key: value}, handle)
            FakeScheduler(self.path, ['a']).save()
            self.assertEqual({'a': 'new'}, self.states())
            self.assertIn('Cannot keep the states of the other schedulers',
                          self.logger.error.call_args.args[0])
            self.logger.error.reset_mock()

    def test_lock_that_nobody_releases(self):
        FakeScheduler(self.path, ['a']).save()
        with open(self.path + '.lock', 'w') as handle, \
                mock.patch.object(retention_mod, 'LOCK_TIMEOUT', 0.3):
            fcntl.flock(handle, fcntl.LOCK_EX)
            start = time.monotonic()
            sched = FakeScheduler(self.path, ['b'])
            sched.save()
            self.assertTrue(sched.load())
            self.assertLess(time.monotonic() - start, 5)
        self.assertEqual({'a': 'new', 'b': 'new'}, self.states())
        self.assertEqual(2, len(self.warnings()))
        self.assertIn('Cannot lock %s.lock: no answer in 0 seconds' % self.path,
                      self.warnings()[0])
        # The requests that nobody waits for must not keep the lock
        for thread in threading.enumerate():
            if thread is not threading.current_thread():
                thread.join(10)
        sched.save()
        self.assertEqual(2, len(self.warnings()))

    def test_network_lock_that_hangs(self):
        """Even the request that should not wait does not come back"""
        answer = threading.Event()
        self.addCleanup(answer.set)
        with mock.patch.object(retention_mod.fcntl, 'flock',
                               side_effect=lambda *_: answer.wait()), \
                mock.patch.object(retention_mod, 'LOCK_TIMEOUT', 0.1):
            FakeScheduler(self.path, ['a']).save()
        self.assertEqual({'a': 'new'}, self.states())
        self.assertEqual(1, len(self.warnings()))

    def test_file_system_without_lock(self):
        FakeScheduler(self.path, ['a']).save()
        with mock.patch.object(retention_mod.fcntl, 'flock',
                               side_effect=OSError(errno.ENOLCK, 'No locks available')):
            FakeScheduler(self.path, ['b']).save()
        self.assertEqual({'a': 'new', 'b': 'new'}, self.states())
        self.assertIn('No locks available', self.warnings()[0])

    def test_no_thread_for_the_lock(self):
        with mock.patch.object(threading.Thread, 'start',
                               side_effect=RuntimeError("can't start new thread")):
            FakeScheduler(self.path, ['a']).save()
        self.assertEqual({'a': 'new'}, self.states())
        self.assertIn("can't start new thread", self.warnings()[0])


class TestRealSchedulers(FakeSatellitesTest):
    """The real daemons and modules, with the configurations of the real dispatcher."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, 'retention.dat')
        self.apps = {}

    def configure(self, **spares):
        """The arbiter starts with these schedulers: name=is it a spare one?"""
        self.objects = HOSTS + CONTACT + ARBITERS + SATELLITES + (
            'define module{\n module_name retention-pickle\n module_type '
            'pickle_retention_file\n path %s\n}\n' % self.path) + ''.join(
            daemon('scheduler', name, 7768, spare=spare, modules='retention-pickle')
            for name, spare in spares.items())
        super().setUp()
        self.tick()

    def start_scheduler(self, name):
        app = self.apps[name] = Shinken(None, False, False, False, None, '')
        app.load_config_file()
        app.modules_dir = MODULES_DIR
        app.http_daemon = mock.Mock()
        app.load_modules_manager()

    def run_scheduler(self, name, *turns):
        """Run the main loop with the last configuration until a turn, a function, stops it."""
        app, turns = self.apps[name], list(turns)
        app.interface.put_conf(pickle.loads(pickle.dumps(self.daemons[name].confs[-1])))

        def handle_requests(timeout):
            time_hacker.time_warp(1)
            turns.pop(0)()
            return 0, [], 0
        # The other schedulers are other processes
        with mock.patch.object(app, 'handleRequests', handle_requests), \
                mock.patch.object(retention_mod.PickleRetentionFile, 'saved_hosts', {}):
            app.do_loop_turn()
        self.assertEqual([], turns)

    def stop(self, name):
        return lambda: self.apps[name].manage_signal(signal.SIGTERM, None)

    def give_back(self, name):
        return lambda: self.apps[name].interface.wait_new_conf()

    def send(self, name, *commands):
        """Send commands for each host of a scheduler: %s is the name of the host"""
        self.apps[name].interface.run_external_commands([
            '[%d] %s' % (time.time(), command % host.get_name())
            for command in commands for host in self.apps[name].sched.hosts])

    def make_problems(self, name, end):
        """Its hosts are down, in a downtime, acknowledged and with a comment"""
        now = time.time()

        def lost():
            self.send(name, 'PROCESS_HOST_CHECK_RESULT;%s;2;lost')
        self.run_scheduler(name, lost, lambda: None, lost, lambda: self.send(
            name, 'SCHEDULE_HOST_DOWNTIME;%%s;%d;%d;1;0;0;admin;works' % (now, now + 9999),
            'ADD_HOST_COMMENT;%s;1;admin;note of ' + name,
            'ACKNOWLEDGE_HOST_PROBLEM;%s;1;0;1;admin;seen'), lambda: None, end)

    @staticmethod
    def problem(name):
        """What look() gives for a host after make_problems(name)"""
        return 'DOWN', 'HARD', True, True, ('note of ' + name, 'period.', 'seen')

    def look(self, *names):
        """The states of the hosts when these schedulers start again"""
        seen = {}

        def look():
            sched = self.apps[name].sched
            self.assertEqual({c.id: c for host in sched.hosts for c in host.comments},
                             sched.comments)
            seen.update({host.get_name(): (
                host.state, host.state_type, host.problem_has_been_acknowledged,
                host.in_scheduled_downtime,
                tuple(sorted(c.comment if c.entry_type != 2 else c.comment.split()[-1]
                             for c in host.comments)))
                for host in sched.hosts})
        for name in names:
            self.start_scheduler(name)
            self.run_scheduler(name, look, self.stop(name))
        return seen

    def hosts_of(self, name):
        return {host.get_name() for host in self.apps[name].sched.hosts}

    def test_whole_stack_stops_and_starts(self):
        self.configure(one=0, two=0)
        for name in 'one', 'two':
            self.start_scheduler(name)
            self.make_problems(name, self.stop(name))
        expected = {host: self.problem(name) for name in ('one', 'two')
                    for host in self.hosts_of(name)}
        self.assertEqual(4, len(expected))
        # Each stop writes the states of the other one again
        for names in ('one', 'two'), ('two', 'one'), ('one', 'two'):
            self.assertEqual(expected, self.look(*names))

    def test_single_scheduler_and_its_spare(self):
        self.configure(one=0, spare=1)
        self.start_scheduler('one')
        self.make_problems('one', self.stop('one'))
        with open(self.path, 'rb') as handle:
            self.assertEqual({'hosts', 'services', 'contacts', 'program', 'savers'},
                             set(pickle.load(handle)))
        self.kill('one')
        self.tick_until(lambda: self.manager() == 'spare', 300)
        self.assertEqual({self.problem('one')}, set(self.look('spare').values()))

    def test_single_scheduler(self):
        self.configure(one=0)
        self.start_scheduler('one')
        self.make_problems('one', self.stop('one'))
        self.assertEqual({self.problem('one')}, set(self.look('one').values()))
        with open(self.path, 'rb') as handle:
            self.assertEqual({'hosts', 'services', 'contacts', 'program'},
                             set(pickle.load(handle)))
        self.assertEqual({'retention.dat', 'retention.dat.bak'},
                         set(os.listdir(os.path.dirname(self.path))))

    def test_spare_that_replaces_one_of_two(self):
        self.configure(one=0, two=0, spare=1)
        for name in 'one', 'two':
            self.start_scheduler(name)
            self.make_problems(name, self.stop(name))
        self.kill('one')
        self.tick_until(lambda: self.daemons['spare'].managed, 300)
        self.assertEqual({host: self.problem('one') for host in self.hosts_of('one')},
                         self.look('spare'))
        self.start_scheduler('spare')
        self.make_problems('spare', self.stop('spare'))
        self.assertEqual({('note of one', 'note of spare', 'period.', 'period.', 'seen', 'seen')},
                         {comments for (*_, comments) in self.look('two', 'one').values()
                          if 'note of one' in comments})

    def test_scheduler_that_was_frozen(self):
        """The spare worked meanwhile. The other one must not write its old states"""
        for schedulers in {'one': 0, 'spare': 1}, {'one': 0, 'two': 0, 'spare': 1}:
            with self.subTest(schedulers):
                self.configure(**schedulers)
                self.start_scheduler('one')
                self.start_scheduler('spare')

                def freeze():
                    self.kill('one')
                    self.tick_until(lambda: self.daemons['spare'].managed, 300)
                    self.make_problems('spare', self.stop('spare'))
                    self.give_back('one')()
                self.run_scheduler('one', lambda: self.send('one', 'ADD_HOST_COMMENT;%s;1;a;old'),
                                   freeze)
                self.assertEqual({host: self.problem('spare') for host in self.hosts_of('one')},
                                 self.look('spare'))
                os.unlink(self.path)

    def test_host_that_moves_to_a_new_scheduler(self):
        """Its states come with it, with numbers that the other hosts may have too"""
        self.configure(one=0, two=0)
        self.start_scheduler('one')

        def run_the_other():
            # In its process, the numbers start from the same one
            with mock.patch.object(Comment, 'id', self.first_id):
                self.start_scheduler('two')
                self.make_problems('two', self.stop('two'))
        self.first_id = Comment.id
        self.make_problems('one', lambda: run_the_other() or self.stop('one')())
        expected = {host: self.problem(name) for name in ('one', 'two')
                    for host in self.hosts_of(name)}
        self.configure(two=0)
        self.assertEqual(expected, self.look('two'))
        self.configure(one=0, two=0)
        self.assertEqual(expected, self.look('one', 'two'))


if __name__ == '__main__':
    unittest.main()
