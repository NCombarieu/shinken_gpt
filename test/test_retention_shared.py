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
import itertools
import multiprocessing
import os
import pickle
import re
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
from test_mod_retention_pickle import MODULES_DIR, REPO, make_module, retention_mod

from shinken.comment import Comment
from shinken.daemons.schedulerdaemon import Shinken

DAY = 86400
ALL_HOSTS = ('a', 'b', 'c')


class FakeScheduler:
    """A scheduler that has just received its configuration, with the states that the test gives,
    and its module. The other schedulers have the other hosts of ALL_HOSTS, one each."""

    def __init__(self, path, hosts, schedulers=2, spares=0, name=None, made_for=None):
        self.module = make_module(path)
        made_for = made_for or 'scheduler of ' + hosts[0]
        others = [host for host in ALL_HOSTS if host not in hosts] if schedulers > 1 else []
        self.conf = SimpleNamespace(
            nb_instances=schedulers, nb_schedulers=schedulers + spares,
            instance_name=name or made_for, made_for=made_for,
            scheduler_names=[made_for] + ['scheduler of ' + host for host in others],
            other_elements=dict.fromkeys(others),
            retention_update_interval=60)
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
    sched.conf.scheduler_names = ['scheduler of h%d' % other for other in range(4)]
    sched.conf.other_elements = [host + str(other) for host in 'gh' for other in range(4)]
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
        self.spares, self.interval = 1, 60
        self.lock_timeout = retention_mod.LOCK_TIMEOUT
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
        """The usual case: it does not read what it replaces, there is no lock."""
        FakeScheduler(self.path, ['removed', 'b']).save()
        sched = FakeScheduler(self.path, ['a', 'b'], schedulers=1)
        with mock.patch.object(sched.module, 'read_retention_file') as read:
            sched.save()
        read.assert_not_called()
        content = self.content()
        self.assertEqual({'a', 'b'}, set(content.pop('savers')))
        self.assertEqual({'scheduler of a'}, set(content.pop('schedulers')))
        self.assertEqual(sched.get_retention_data(), content)
        os.unlink(self.path + '.lock')
        sched.save()
        self.assertTrue(sched.load())
        self.assertEqual({'retention.dat', 'retention.dat.bak'}, set(os.listdir(self.tmpdir)))

    def test_unknown_number_of_schedulers(self):
        """Another daemon, or an arbiter of an older version: the file only has what it saves"""
        sched = FakeScheduler(self.path, ['a'])
        sched.save()
        sched = FakeScheduler(self.path, ['b'])
        del sched.conf.nb_instances, sched.conf.nb_schedulers, sched.conf.scheduler_names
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
        spare = FakeScheduler(self.path, ['a'], name='spare')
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
        self.assertEqual({'scheduler of a', 'scheduler of b'}, set(content.pop('schedulers')))
        self.assertEqual({'hosts', 'services', 'contacts', 'program'}, set(content))
        self.assertEqual({'state': 'new'}, content['hosts']['a'])
        with open(self.path, 'rb') as handle:
            self.assertEqual(b'\x80\x02', handle.read(2))
        # One of them writes it again
        with open(self.path, 'wb') as handle:
            del content['contacts'], content['program']
            pickle.dump(content, handle, 2)
        FakeScheduler(self.path, ['b']).save()
        one = FakeScheduler(self.path, ['a'])
        one.load()
        self.assertEqual({'a': 'new'}, one.states)
        one.save()
        self.assertEqual({'a': 'new', 'b': 'new'}, self.states())

    def test_older_versions_do_not_see_the_hosts_that_left(self):
        """After a rollback the hosts are shared as before, and they do not know the savers"""
        FakeScheduler(self.path, ['a', 'c']).save()
        one = FakeScheduler(self.path, ['a'])
        for hours in 0, 1:
            with self.days_ago(-hours / 24):
                one.save()
            self.assertEqual({'a': 'new'}, self.states())
            self.assertEqual({'hosts': {'c': {'state': 'new'}},
                              'services': {('c', 'ping'): {'state': 'new'}}},
                             self.content()['left'])
        # Not for long: its new scheduler has saved it here, or it has another file
        for hours in 1.5, 3:
            with self.days_ago(-hours / 24):
                one.save()
        self.assertEqual({'a'}, set(self.content()['savers']))
        self.assertNotIn('left', self.content())

    # ------------------------------------------------------------------ what is forgotten
    def test_removed_host(self):
        """It is not in the configuration any more: forget it, like a single scheduler"""
        two = FakeScheduler(self.path, ['b'])
        one = FakeScheduler(self.path, ['a', 'removed'])
        one.save()
        two.save()
        # The one that has not received the new configuration yet does not know it
        self.assertEqual({'a': 'new', 'b': 'new', 'removed': 'new'}, self.states())
        for host in 'a', 'b':
            one.save()
            FakeScheduler(self.path, [host]).save()
            self.assertEqual({'a': 'new', 'b': 'new'}, self.states())
        # It comes back, on any scheduler: its old problem does not
        for host in 'a', 'b':
            sched = FakeScheduler(self.path, [host, 'removed'])
            sched.load()
            self.assertEqual({host: 'new', 'removed': None}, sched.states)

    def test_host_that_an_old_configuration_does_not_know(self):
        """The arbiter added it while this scheduler was cut from the network"""
        master = FakeScheduler(self.path, ['a'], 1, 1)
        spare = FakeScheduler(self.path, ['a', 'added'], 1, 1, name='spare')
        for save in spare.save, spare.give_back:
            save()
            master.save()
            self.assertEqual({'a': 'new', 'added': 'new'}, self.states())
            restarted = FakeScheduler(self.path, ['a', 'added'], 1, 1)
            restarted.load()
            self.assertEqual({'a': 'new', 'added': 'new'}, restarted.states)

    def test_host_that_comes_back(self):
        """It was on another scheduler meanwhile"""
        other_path = self.path + '-two'
        for path in other_path, self.path:
            with self.subTest(path):
                FakeScheduler(path, ['c']).save()
                one = FakeScheduler(self.path, ['a', 'b'])
                one.change('acknowledged')
                one.save()
                two = FakeScheduler(path, ['c', 'b'])
                two.load()
                self.assertEqual({'b': None if path == other_path else 'acknowledged',
                                  'c': 'new'}, two.states)
                # Its scheduler saves without it once, or again and again
                for _ in range(2):
                    one = FakeScheduler(self.path, ['a'])
                    one.load()
                    one.save()
                    one = FakeScheduler(self.path, ['a', 'b'])
                    one.load()
                    # Each one has its own file: it knows nothing about what happened. With the
                    # same file, the other one is only late, and will save its states
                    self.assertEqual({'a': 'acknowledged',
                                      'b': None if path == other_path else 'acknowledged'},
                                     one.states)

    def save_like_an_older_version(self, hosts):
        with open(self.path, 'wb') as handle:
            pickle.dump(FakeScheduler(self.path, hosts).get_retention_data(), handle)

    def test_host_that_comes_back_in_an_old_file(self):
        """Its scheduler had other hosts only once, with one save or more"""
        for configurations in ['a'], ['ab'], ['ab', 'a']:
            for saves in 1, 3:
                with self.subTest(configurations, saves=saves):
                    self.save_like_an_older_version(['a', 'c', 'removed'])
                    for hosts in configurations:
                        sched = FakeScheduler(self.path, hosts)
                        sched.load()
                        for _ in range(saves):
                            sched.save()
                        self.assertNotIn('removed', self.states())
                    sched = FakeScheduler(self.path, ['a', 'b', 'c', 'removed'])
                    sched.load()
                    self.assertEqual({'a': 'new', 'b': None, 'c': None, 'removed': None},
                                     sched.states)
                    os.unlink(self.path)

    def test_old_file_of_several_schedulers(self):
        """The first one that saves does not know if the others have this file too: they do"""
        self.save_like_an_older_version(['a', 'b'])
        one = FakeScheduler(self.path, ['a'])
        for _ in range(2):
            one.save()
            two = FakeScheduler(self.path, ['b'])
            two.load()
            self.assertEqual({'b': 'new'}, two.states)
        two.save()
        one = FakeScheduler(self.path, ['a', 'b'])
        one.load()
        self.assertEqual({'a': 'new', 'b': 'new'}, one.states)

    def test_host_that_comes_back_when_the_spare_works(self):
        """The active scheduler and its spare one have a file, the other scheduler has another"""
        for names in itertools.product((None, 'spare'), repeat=3):
            with self.subTest(names):
                for name, hosts in zip(names, ('abc', 'ab', 'a')):
                    FakeScheduler(self.path, hosts, name=name).save()
                for name in None, 'spare':
                    sched = FakeScheduler(self.path, 'abc', name=name)
                    sched.load()
                    self.assertEqual({'a': 'new', 'b': None, 'c': None}, sched.states)

    def test_host_that_comes_back_when_a_scheduler_was_added(self):
        """It was saved by the spare one, with another number of configuration"""
        FakeScheduler(self.path, ['a', 'c'], name='spare').save()
        for hosts, expected in (['a'], {'a': 'new'}), (['a', 'c'], {'a': 'new', 'c': None}):
            sched = FakeScheduler(self.path, hosts)
            sched.load()
            self.assertEqual(expected, sched.states)
            sched.save()

    def test_host_that_comes_back_when_its_scheduler_was_renamed(self):
        for hosts in ['a', 'c'], ['a']:
            FakeScheduler(self.path, hosts).save()
        for hosts, expected in (['a'], {'a': 'new'}), (['a', 'c'], {'a': 'new', 'c': None}):
            sched = FakeScheduler(self.path, hosts, made_for='renamed')
            sched.load()
            self.assertEqual(expected, sched.states)
            sched.save()

    def test_host_that_comes_back_from_a_dead_scheduler(self):
        """The configuration changed while this one was dead: it never had the host"""
        with self.days_ago(2):
            FakeScheduler(self.path, ['c']).save()
        FakeScheduler(self.path, ['a', 'b']).save()
        FakeScheduler(self.path, ['a']).save()
        one = FakeScheduler(self.path, ['a', 'b', 'c'])
        one.conf.scheduler_names.append('scheduler of c')
        one.load()
        self.assertEqual({'a': 'new', 'b': 'new', 'c': 'new'}, one.states)

    def test_host_that_waits_for_its_scheduler(self):
        """It moved to a scheduler that starts later. The first one still saves meanwhile"""
        for hours, expected in ([1], 'new'), ([], 'new'), ([1, 2, 23], None):
            with self.subTest(hours):
                FakeScheduler(self.path, ['a', 'b']).save()
                for hour in hours:
                    with self.days_ago(-hour / 24):
                        FakeScheduler(self.path, ['a']).save()
                with self.days_ago(-1):
                    two = FakeScheduler(self.path, ['b'])
                    two.load()
                self.assertEqual({'b': expected}, two.states)

    # ------------------------------------------------------------------ whole configurations
    def receive(self, parts, name, path=None, by=None):
        """A scheduler, or the spare one ``by``, receives the configuration ``parts``, that gives
        the hosts of each scheduler, and loads the file."""
        sched = FakeScheduler(path or self.path, parts[name], len(parts), self.spares, by or name,
                              name)
        sched.conf.scheduler_names = list(parts)
        sched.conf.retention_update_interval = self.interval
        sched.conf.other_elements = [host for other in parts if other != name
                                     for host in parts[other]]
        sched.load()
        return sched

    def minutes_later(self, minutes):
        return self.days_ago(-minutes / 1440)

    def acknowledge(self, parts, name, path=None, by=None):
        """The scheduler saves the acknowledgements of its hosts"""
        sched = self.receive(parts, name, path, by)
        sched.change('acknowledged')
        sched.save()
        return sched

    def test_host_that_comes_back_after_a_rename(self):
        """Separate files. The host moved with the same reload, or with another one"""
        before, after = {'one': 'ab', 'two': 'cd'}, {'renamed': 'cd', 'two': 'ab'}
        for steps in ([after], [{'renamed': 'ab', 'two': 'cd'}, after],
                      [{'one': 'cd', 'two': 'ab'}, after]):
            with self.subTest(steps):
                self.acknowledge(before, 'one')
                for parts in steps:
                    sched = self.receive(parts, next(iter(parts)))
                    sched.change('acknowledged')
                    sched.save()
                self.assertEqual({'c': 'acknowledged', 'd': 'acknowledged'}, sched.states)
                # The problem was solved on the other scheduler. This one is new
                self.assertEqual({'a': None, 'b': None}, self.receive(before, 'one').states)

    def test_spare_of_two_schedulers_with_separate_files(self):
        """It has the file of the first one, and replaces the second one twice"""
        parts = {'one': 'a', 'two': 'b'}
        for killed in False, True:
            for saves_of_the_first in 1, 2:
                with self.subTest(killed=killed, saves=saves_of_the_first):
                    with self.days_ago(2):
                        self.receive(parts, 'one').save()
                        spare = self.acknowledge(parts, 'two', by='spare')
                        if not killed:
                            spare.give_back()
                    for save in reversed(range(saves_of_the_first)):
                        with self.days_ago(save):
                            self.receive(parts, 'one').save()
                    self.assertEqual({'b': None}, self.receive(parts, 'two', by='spare').states)

    def test_spare_of_two_schedulers_that_works_again_soon(self):
        """The first one saves each hour in its file, whatever the minute"""
        parts = {'one': 'a', 'two': 'b'}
        for minutes in 60, 74:
            with self.subTest(minutes):
                one = self.receive(parts, 'one')
                self.acknowledge(parts, 'two', by='spare').give_back()
                with self.minutes_later(minutes):
                    one.save()
                with self.minutes_later(minutes + 45):
                    self.assertEqual({'b': None}, self.receive(parts, 'two', by='spare').states)

    def test_schedulers_that_have_their_own_files(self):
        """Two machines without a shared disk. A scheduler gives its hosts back, and saves nothing
        until it has them again: its acknowledgement is maybe the one of an older problem"""
        parts = {'one': 'a'}
        for self.interval, by in itertools.product((0, 1, 60), ('spare', None)):
            with self.subTest(by, interval=self.interval):
                self.acknowledge(parts, 'one', by=by).give_back()
                for minutes, expected in (70, 'acknowledged'), (80, None):
                    with self.minutes_later(minutes):
                        self.assertEqual({'a': expected}, self.receive(parts, 'one', by=by).states)
                os.unlink(self.path)

    def test_spare_of_two_schedulers_with_its_own_file(self):
        """It works for one, then for the other: the file does not change between the two"""
        before, after = {'one': 'ab', 'two': 'cd'}, {'one': 'bc', 'two': 'ad'}
        for minutes, expected in (45, 'acknowledged'), (1440, None):
            with self.subTest('a reload moved a host while the spare one worked', wait=minutes):
                self.acknowledge(before, 'one', by='spare')
                with self.minutes_later(10):
                    self.receive(after, 'one', by='spare').give_back()
                with self.minutes_later(minutes):
                    self.assertEqual({'a': expected, 'd': None},
                                     self.receive(after, 'two', by='spare').states)
                os.unlink(self.path)
            with self.subTest('the spare one was stopped while it worked', wait=minutes):
                self.acknowledge(before, 'one', by='spare')
                with self.minutes_later(10):
                    self.receive(before, 'two', by='spare').give_back()
                with self.minutes_later(minutes):
                    self.assertEqual({'a': expected, 'b': expected},
                                     self.receive(before, 'one', by='spare').states)
                os.unlink(self.path)

    def test_power_cut_after_the_return_of_the_first_scheduler(self):
        """One file. Everything is killed before it saves what the spare one gave back"""
        self.receive({'one': 'a'}, 'one').save()
        self.acknowledge({'one': 'a'}, 'one', by='spare').give_back()
        with self.days_ago(-7):
            self.assertEqual({'a': 'acknowledged'}, self.receive({'one': 'a'}, 'one').states)

    def test_two_dead_schedulers_and_one_spare(self):
        """A common file. The spare one restarts, and the arbiter gives it the configuration of the
        second one. The first one is started some hours later: its hosts waited for it"""
        parts = {'one': 'a', 'two': 'b'}
        for name in parts:
            self.acknowledge(parts, name)
        self.receive(parts, 'one', by='spare').save()
        spare = self.receive(parts, 'two', by='spare')
        for hours in 1, 2, 3:
            with self.minutes_later(60 * hours):
                spare.save()
        with self.minutes_later(200):
            self.assertEqual({'a': 'acknowledged'}, self.receive(parts, 'one').states)

    def test_host_that_comes_back_when_the_spare_replaced_the_other(self):
        """Separate files, the spare one has the file of the first scheduler"""
        before, after = {'one': 'ac', 'two': 'b'}, {'one': 'a', 'two': 'bc'}
        self.acknowledge(before, 'one')
        self.receive(before, 'two', by='spare').give_back()
        for _ in range(2):
            self.receive(after, 'one').save()
        self.assertEqual({'a': 'acknowledged', 'c': None}, self.receive(before, 'one').states)

    def test_scheduler_without_hosts(self):
        """One file. The hosts go to a scheduler that is killed before it saves them"""
        for before, after, name in (({'one': 'ab'}, {'one': '', 'two': 'ab'}, 'two'),
                                    ({'one': 'ab'}, {'one': 'ab', 'two': ''}, 'one'),
                                    ({'one': 'ab', 'two': ''}, {'two': 'ab', 'one': ''}, 'two'),
                                    ({'one': 'a', 'two': 'b'}, {'one': '', 'two': 'ab'}, 'two')):
            for self.spares, saves in itertools.product((0, 1), ([], [30], [0, 40])):
                with self.subTest(after, before=before, saves=saves, spares=self.spares):
                    for scheduler in before:
                        self.acknowledge(before, scheduler)
                    idle = self.receive(after, 'one' if name == 'two' else 'two')
                    for minutes in saves:
                        with self.minutes_later(minutes):
                            idle.save()
                    for minutes in 41, 45:
                        with self.minutes_later(minutes):
                            self.assertEqual({'a': 'acknowledged', 'b': 'acknowledged'},
                                             self.receive(after, name).states)
                    os.unlink(self.path)

    def test_removed_scheduler_that_still_works(self):
        """One file. It is stopped hours after the reload, the one that stays is killed then"""
        for before, self.spares in itertools.product(
                ({'one': 'ab', 'two': ''}, {'one': 'ab', 'two': 'c'}), (0, 1)):
            with self.subTest(before, spares=self.spares):
                removed = self.receive(before, 'two')
                one = self.acknowledge(before, 'one')
                removed.save()
                one = self.receive({'one': 'abcd'}, 'one')
                one.change('acknowledged')
                for minutes, sched in (60, one), (90, removed), (120, one), (180, removed):
                    with self.minutes_later(minutes):
                        sched.save()
                with self.minutes_later(210):
                    self.assertEqual({'acknowledged'},
                                     set(self.receive({'one': 'abcd'}, 'one').states.values()))
                os.unlink(self.path)

    def test_removed_scheduler_that_was_stopped_before(self):
        """One file. The others have its hosts seconds or hours later, whoever saves first"""
        before = {'one': 'a', 'two': 'bc', 'three': 'd'}
        after = {'one': 'ab', 'three': 'cd'}
        for hours in 0, 1, 5:
            with self.subTest(hours):
                for name in before:
                    self.acknowledge(before, name)
                one, three = self.receive(before, 'one'), self.receive(before, 'three')
                for hour in range(hours + 1):
                    with self.minutes_later(60 * hour):
                        one.save()
                        three.save()
                with self.minutes_later(60 * hours + 1):
                    one = self.receive(after, 'one')
                    self.assertEqual({'a': 'acknowledged', 'b': 'acknowledged'}, one.states)
                with self.minutes_later(60 * hours + 61):
                    one.save()
                    self.assertEqual({'c': 'acknowledged', 'd': 'acknowledged'},
                                     self.receive(after, 'three').states)
                os.unlink(self.path)

    def test_host_that_a_spare_one_saved_for_another_scheduler(self):
        """One file. The host went to a scheduler that did not start, then to this one"""
        self.acknowledge({'one': 'ac', 'two': 'b'}, 'one', by='spare')
        self.receive({'one': 'a', 'two': 'b', 'three': 'c'}, 'one', by='spare').save()
        two = self.receive({'one': '', 'two': 'ac', 'three': 'b'}, 'two')
        self.assertEqual({'a': 'acknowledged', 'c': 'acknowledged'}, two.states)

    def test_host_removed_while_an_old_configuration_works(self):
        """The first scheduler is cut from the arbiter and still saves it. It is added again"""
        master = self.receive({'one': 'ab'}, 'one')
        spare = self.receive({'one': 'a'}, 'one', by='spare')
        for sched in master, spare, master, spare:
            sched.save()
        self.assertEqual({'a': 'new', 'b': None}, self.receive({'one': 'ab'}, 'one').states)

    def test_files_of_the_previous_versions(self):
        """With the number of the configuration, or the name of its scheduler, and a boolean"""
        parts, now = {'one': 'ac', 'two': 'b'}, time.time()
        for owners in (0, 1), ('one', 'two'):
            for received in now - 99, 0:
                with self.subTest(owners, received=received):
                    content = self.acknowledge({'one': 'abc'}, 'one').get_retention_data()
                    content['savers'] = {
                        'a': (received, now - 9, 'one', owners[0], False),
                        'b': (received, now - 9, 'spare', owners[1], False),
                        'c': (now - 999, now - 99, 'one', owners[0], True)}
                    with open(self.path, 'wb') as handle:
                        pickle.dump(content, handle)
                    for minutes in 0, 60, 120:
                        with self.minutes_later(minutes):
                            for name in parts:
                                sched = self.receive(parts, name)
                                self.assertEqual({'acknowledged'}, set(sched.states.values()))
                                sched.save()

    def test_long_stop(self):
        """Everything was stopped for a month, or the file comes from an old backup"""
        with self.days_ago(31):
            for name in 'a', 'b':
                FakeScheduler(self.path, [name]).save()
        # The first one that starts already saves its states before the other one starts
        one, two = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        one.load()
        one.save()
        two.load()
        self.assertEqual({'b': 'new'}, two.states)

    def test_long_stop_of_one_scheduler(self):
        """The others save again and again meanwhile"""
        one, two = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        two.save()
        for days, hosts in (8, {'a', 'b'}), (29, {'a', 'b'}), (31, {'a'}):
            for _ in range(2):
                with self.days_ago(-days):
                    one.save()
            self.assertEqual(hosts, set(self.states()))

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
        spare = FakeScheduler(self.path, ['a', 'b'], schedulers, spares=1, name='spare')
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
                for hours, expected in (0.9, 'spare'), (1.1, 'spare'), (1.9, 'master'):
                    with self.days_ago(-hours / 24):
                        master.save()
                        self.assert_saved('by the ' + expected)

    def test_first_scheduler_that_stops_while_the_spare_works(self):
        """An administrator chose the work of the spare one, and stops the scheduler that was cut
        from the arbiter. It saw the last save of the spare one, that is killed before the next"""
        for schedulers in 1, 2:
            with self.subTest(schedulers=schedulers):
                master, spare = self.replace(schedulers)
                for minutes, sched in enumerate((spare, master, spare, master)):
                    with self.days_ago(-30 * minutes / 1440):
                        sched.save()
                        self.assert_saved('by the spare')
                master.must_run = False
                with self.days_ago(-1.75 / 24):
                    master.save()
                self.assert_saved('by the spare')

    def test_spare_with_a_wrong_clock(self):
        """It saved its states a year ahead, then it was killed"""
        master, _ = self.replace(1)
        with self.days_ago(-365):
            spare = FakeScheduler(self.path, ['a', 'b'], 1, 1, name='spare')
            spare.change('by the spare')
            spare.save()
        master.save()
        self.assertEqual({'by the spare'}, set(self.states().values()))
        master.save()
        self.assert_saved('by the master')

    def test_spare_ahead_that_gives_the_hosts_back(self):
        """The first scheduler gets the states of the spare one, whatever the clocks say"""
        for schedulers in 1, 2:
            for hours in 2, 24 * 365:
                with self.subTest(schedulers=schedulers, hours=hours):
                    self.replace(schedulers)
                    with self.days_ago(-hours / 24):
                        spare = FakeScheduler(self.path, ['a', 'b'], schedulers, 1, name='spare')
                        spare.change('by the spare')
                        spare.give_back()
                    master = FakeScheduler(self.path, ['a', 'b'], schedulers, 1)
                    self.assertTrue(master.load())
                    self.assertEqual({'by the spare'}, set(master.states.values()))
                    master.change('by the master')
                    master.save()
                    self.assertEqual({'by the master'}, {self.states()[name] for name in 'ab'})
                    os.unlink(self.path)

    def test_clock_that_was_ahead(self):
        """At the start of the machine, before the time was set. The scheduler is then restarted,
        or its spare one replaces it. They are right against one that did not stop"""
        for hours in 1, 24 * 365:
            for name in None, 'spare':
                with self.subTest(hours, name=name):
                    with self.days_ago(-hours / 24):
                        first = FakeScheduler(self.path, ['a', 'b'], 1, 1)
                        first.save()
                    first.save()
                    for state in 'second', 'third':
                        sched = FakeScheduler(self.path, ['a', 'b'], 1, 1, name=name)
                        sched.load()
                        sched.change(state)
                        sched.save()
                        self.assertEqual({'a': state, 'b': state}, self.states())
                        first.save()
                        self.assertEqual({'a': state, 'b': state}, self.states())
                    os.unlink(self.path)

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

    def test_wait_shorter_than_a_stop(self):
        """A scheduler that is killed while it waits saves nothing. The write takes some time"""
        delays = {}
        for path, pattern in (('compose.yaml', r'stop_grace_period: (\d+)s'),
                              ('deploy/quadlet/shinken-scheduler.container',
                               r'--stop-timeout=(\d+)'),
                              ('packaging/systemd/shinken-scheduler.service',
                               r'TimeoutStopSec=(\d+)')):
            with open(os.path.join(REPO, path), encoding='utf-8') as handle:
                delays[path] = int(re.search(pattern, handle.read()).group(1))
        self.assertLessEqual(self.lock_timeout + 15, min(delays.values()), delays)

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

    def test_network_file_system_that_hangs(self):
        """The machine that has the file is down: the scheduler must go on, and wait only once"""
        other, sched = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        other.save()
        answer = threading.Event()
        self.addCleanup(answer.set)
        # Not the opening of the lock: a client of NFS may do it without its server
        with mock.patch.object(retention_mod.os, 'statvfs', side_effect=lambda _: answer.wait()), \
                mock.patch.object(retention_mod, 'LOCK_TIMEOUT', 0.1), \
                mock.patch.object(retention_mod, 'LOAD_TIMEOUT', 0.2):
            with mock.patch.object(sched.module, 'write_retention_file') as write:
                self.assertFalse(sched.module.update_retention_objects(sched))
                self.assertFalse(sched.load())
                retention_mod.LOCK_TIMEOUT = 60
                start = time.monotonic()
                self.assertFalse(sched.module.update_retention_objects(sched))
                self.assertLess(time.monotonic() - start, 5)
                write.assert_not_called()
            self.assertIn('The file system does not answer',
                          str(self.logger.error.call_args.args[2]))
            # A spare one needs the states: it waits more, until the server forgets a dead machine
            retention_mod.LOCK_TIMEOUT, retention_mod.LOAD_TIMEOUT = 0.1, 60
            timer = threading.Timer(0.5, answer.set)
            timer.start()
            other.change(None)
            self.assertTrue(other.load())
            self.assertEqual({'a': 'new'}, other.states)
            timer.join()
        retention_mod.FileLock.waiting[self.path + '.lock'].join(60)
        sched.save()
        self.assertEqual({'a': 'new', 'b': 'new'}, self.states())
        self.assertEqual([], self.warnings())

    def test_network_file_system_with_an_error(self):
        """The option "soft" of NFS: each request ends after a delay, one by save is enough"""
        for number in errno.EIO, errno.ENODEV:
            sched = FakeScheduler(self.path, ['a'])
            with mock.patch.object(retention_mod.os, 'statvfs',
                                   side_effect=OSError(number, os.strerror(number))), \
                    mock.patch.object(retention_mod, 'LOAD_TIMEOUT', 0), \
                    mock.patch.object(sched.module, 'write_retention_file') as write, \
                    mock.patch.object(sched.module, 'read_retention_file') as read:
                self.assertFalse(sched.module.update_retention_objects(sched))
                self.assertFalse(sched.load())
            write.assert_not_called()
            read.assert_not_called()

    def test_network_file_system_that_starts(self):
        """With "soft" or an automount, the server that starts after the scheduler is first an
        error, after 30 seconds: the states are worth more of them. A wrong permission is not"""
        FakeScheduler(self.path, ['a']).save()
        sched = FakeScheduler(self.path, ['a'])
        sched.change(None)
        down = OSError(errno.ENODEV, 'No such device')
        with mock.patch.object(retention_mod.time, 'sleep') as sleep, \
                mock.patch.object(retention_mod.os, 'statvfs') as question:
            question.side_effect = [down, down, None]
            self.assertTrue(sched.load())
            question.side_effect = PermissionError(errno.EACCES, 'Permission denied')
            self.assertFalse(sched.load())
        self.assertEqual({'a': 'new'}, sched.states)
        self.assertEqual(4, question.call_count)
        # After 5 errors in 10 seconds, systemd removes the automount for ever
        self.assertGreater(min(call.args[0] for call in sleep.call_args_list), 10 / 5)

    def test_network_file_system_that_stops_during_the_read(self):
        """The file is good: the one that it replaced must not take its place"""
        other, sched = FakeScheduler(self.path, ['a']), FakeScheduler(self.path, ['b'])
        other.save()
        sched.save()
        content, files = sched.module.read_retention_file(), set(os.listdir(self.tmpdir))
        sched.change(None)
        down = OSError(errno.EIO, 'Input/output error')
        with mock.patch.object(retention_mod.time, 'sleep'), \
                mock.patch.object(retention_mod.os, 'statvfs') as question, \
                mock.patch.object(sched.module, 'read_retention_file') as read:
            read.side_effect, question.side_effect = [down, content], [None, down, None]
            self.assertTrue(sched.load())
            self.assertEqual({'b': 'new'}, sched.states)
            read.side_effect, question.side_effect = [down, content], [None, down]
            self.assertFalse(sched.module.update_retention_objects(sched))
        self.assertEqual({'a': 'new', 'b': 'new'}, self.states())
        self.assertEqual(files, set(os.listdir(self.tmpdir)))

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

    def configure(self, hosts=HOSTS, **spares):
        """The arbiter starts with these schedulers: name=is it a spare one?"""
        self.objects = hosts + CONTACT + ARBITERS + SATELLITES + (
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
            self.assertEqual({'hosts', 'services', 'contacts', 'program', 'savers', 'schedulers'},
                             set(pickle.load(handle)))
        self.kill('one')
        self.tick_until(lambda: self.manager() == 'spare', 300)
        self.assertEqual({self.problem('one')}, set(self.look('spare').values()))

    def test_single_scheduler(self):
        self.configure(one=0)
        self.start_scheduler('one')
        self.make_problems('one', self.stop('one'))
        self.assertEqual({self.problem('one')}, set(self.look('one').values()))
        self.assertEqual({'retention.dat', 'retention.dat.bak'},
                         set(os.listdir(os.path.dirname(self.path))))

    def test_new_configuration_while_the_file_cannot_be_written(self):
        """The states come from the memory, and the file is good again after that"""
        def command(line):
            return lambda: self.apps['one'].interface.run_external_commands(
                ['[%d] %s' % (time.time(), line)])

        def new_configuration():
            command('ENABLE_NOTIFICATIONS')()
            self.apps['one'].interface.put_conf(
                pickle.loads(pickle.dumps(self.daemons['one'].confs[-1])))
        full = OSError(errno.ENOSPC, 'No space left on device')
        for spares in {}, {'spare': 1}:
            with self.subTest(spares):
                self.configure(one=0, **spares)
                self.start_scheduler('one')
                self.run_scheduler('one', command('DISABLE_NOTIFICATIONS'), self.stop('one'))
                self.start_scheduler('one')
                with mock.patch.object(retention_mod.tempfile, 'mkstemp', side_effect=full):
                    self.make_problems('one', new_configuration)
                self.run_scheduler('one', lambda: None, self.stop('one'))
                self.assertTrue(self.apps['one'].sched.conf.enable_notifications)
                self.assertEqual({}, retention_mod.PickleRetentionFile.unsaved)
                self.assertEqual({self.problem('one')}, set(self.look('one').values()))
                os.unlink(self.path)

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

    def test_periodic_saves_do_not_meet(self):
        """Each one holds the lock. These schedulers get their configurations together"""
        def save(_):
            saves[-1].append(len(turns))
        for names, expected in ((['one'], [[60, 120]]),
                                (['one', 'two'], [[30, 90], [60, 120]]),
                                (['one', 'two', 'three'], [[20, 80], [40, 100], [60, 120]])):
            self.configure(**dict.fromkeys(names, 0))
            saves = []
            for name in names:
                self.start_scheduler(name)
                self.daemons[name].confs[-1]['override_conf']['retention_update_interval'] = 1
                saves.append([])
                turns = []
                with mock.patch.object(retention_mod.PickleRetentionFile, 'hook_save_retention',
                                       side_effect=save):
                    self.run_scheduler(name, *[lambda: turns.append(1)] * 129, self.stop(name))
                self.assertEqual(129, saves[-1].pop())  # the stop
            self.assertEqual(expected, sorted(saves))

    def test_removed_host(self):
        """It is new when it comes back: if it has a problem, nobody has acknowledged this one"""
        for spares in {}, {'spare': 1}, {'two': 0}:
            with self.subTest(spares):
                self.configure(one=0, **spares)
                for name in self.daemons:
                    if name in ('one', 'two'):
                        self.start_scheduler(name)
                        self.make_problems(name, self.stop(name))
                names = [name for name in ('one', 'two') if name in self.apps]
                first = HOSTS.index('define host', 1)
                self.configure(HOSTS[first:], one=0, **spares)
                self.assertNotIn('host-0', self.look(*names))
                self.configure(one=0, **spares)
                seen = self.look(*names)
                self.assertEqual(('PENDING', 'HARD', False, False, ()), seen.pop('host-0'))
                self.assertEqual(3, len(seen))
                self.assertLessEqual(set(seen.values()), set(map(self.problem, names)))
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
