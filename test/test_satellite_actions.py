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

"""What a poller or a reactionner does with the actions it has taken."""

import logging
import multiprocessing
import os
import pickle
import shutil
import signal
import tempfile
import threading
import time
import unittest
from queue import Queue
from unittest import mock

import bottle

from shinken.action import Action
from shinken.check import Check
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.schedulerdaemon import Shinken
from shinken.eventhandler import EventHandler
from shinken.http_client import HTTPException
from shinken.log import logger
from shinken.notification import Notification
from shinken.satellite import IForArbiter

# time may be replaced by the fake clock of shinken_test in the same process
real_clock = time.monotonic


def real_sleep(delay):
    threading.Event().wait(delay)


class FakeWorker(object):
    next_id = 0

    def __init__(self, *args, **kwargs):
        self.id = FakeWorker.next_id
        FakeWorker.next_id += 1
        self.alive = True

    def is_alive(self):
        return self.alive

    def start(self):
        pass

    def terminate(self):
        pass

    def join(self, timeout=None):
        pass

    def send_message(self, msg):
        pass


def make_satellite(max_workers=2):
    satellite = Reactionner('', False, False, False, '')
    satellite.min_workers = satellite.max_workers = max_workers
    satellite.processes_by_worker = 10
    satellite.max_plugins_output_length = 8192
    satellite.results_batch = 0
    satellite.aggressive_memory_management = False
    satellite.q_by_mod = {'fork': {}}
    satellite.schedulers[3] = {'name': 'scheduler-1', 'active': True, 'con': None,
                               'push_flavor': 41,
                               'actions': {}, 'wait_homerun': []}
    return satellite


def with_id(action, id):
    """Return what the scheduler sends for this action."""
    action.id = id
    return action.copy_shell()


def make_check(id, command='x'):
    return with_id(Check('scheduled', command, None, 0), id)


def get_conf(**values):
    """A configuration, as sent by the arbiter."""
    conf = dict.fromkeys(('statsd_host', 'statsd_prefix', 'statsd_pattern', 'statsd_types'), '')
    conf.update(reactionner_name='reactionner-1', statsd_enabled=False, statsd_port=8125,
                statsd_interval=5, harakiri_threshold=None, passive=False, satellitemap={},
                max_workers=1, min_workers=1, processes_by_worker=10, max_q_size=0,
                q_factor=0, results_batch=0, polling_interval=1, use_timezone='NOTSET',
                modules=[])
    conf.update(values)
    return {'global': conf, 'schedulers': {3: {
        'name': 'scheduler-1', 'address': '192.0.2.1', 'port': 7768, 'use_ssl': False,
        'hard_ssl_name_check': False, 'active': True, 'timeout': 3, 'data_timeout': 120,
        'push_flavor': 1}}}


class TestSatelliteActions(unittest.TestCase):
    """With fake workers: nobody reads the queues."""

    def setUp(self):
        patcher = mock.patch('shinken.satellite.Worker', FakeWorker)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.satellite = make_satellite()
        self.satellite.manager = mock.Mock(Queue=Queue)
        self.satellite.returns_queue = Queue()
        self.satellite.adjust_worker_number_by_load()
        self.scheduler = self.satellite.schedulers[3]

    def make_actions(self):
        """Two checks, then two notifications and two event handlers."""
        return ([make_check(id) for id in (0, 1)] +
                [with_id(Notification(command='x'), id) for id in (2, 3)] +
                [with_id(EventHandler('x'), id) for id in (4, 5)])

    def queued(self, worker_id):
        return [msg.get_data().id for msg in self.satellite.q_by_mod['fork'][worker_id].queue]

    def take(self, worker_id):
        """The worker takes all the actions of its queue."""
        q = self.satellite.q_by_mod['fork'][worker_id]
        return [q.get().get_data() for _ in range(q.qsize())]

    def test_actions_are_known_until_their_return(self):
        actions = self.make_actions()
        self.satellite.add_actions(actions, 3)
        self.assertEqual(set(range(6)), set(self.scheduler['actions']))
        # The scheduler gives them again: they must not run twice
        self.satellite.add_actions(self.make_actions(), 3)
        first, second = self.satellite.workers
        self.assertEqual(list(range(6)), sorted(self.queued(first) + self.queued(second)))

        for action in self.take(first) + self.take(second):
            action.status = 'done'
            self.satellite.returns_queue.put(action)
        self.satellite.get_workers_results()
        self.assertEqual({}, self.scheduler['actions'])
        self.assertEqual(list(range(6)), sorted(a.id for a in self.scheduler['wait_homerun']))

        # They are done but not sent yet to the scheduler: same thing
        self.satellite.add_actions(self.make_actions(), 3)
        self.assertEqual({}, self.scheduler['actions'])

        # Same id, once it is sent: this is a new action
        del self.scheduler['wait_homerun'][:]
        self.satellite.add_actions(self.make_actions(), 3)
        self.assertEqual(6, len(self.scheduler['actions']))

    def test_dead_worker_with_actions_still_in_its_queue(self):
        self.satellite.add_actions(self.make_actions(), 3)
        dead, alive = self.satellite.workers
        self.assertEqual([0, 2, 4], self.queued(dead))
        self.satellite.workers[dead].alive = False
        self.satellite.check_and_del_zombie_workers()
        # None of them was launched: they all go to the living workers
        self.assertNotIn(dead, self.satellite.workers)
        self.assertEqual(2, len(self.satellite.workers))
        queued = [id for worker_id in self.satellite.workers for id in self.queued(worker_id)]
        self.assertEqual(list(range(6)), sorted(queued))
        self.assertEqual(set(range(6)), set(self.scheduler['actions']))
        self.assertEqual([], self.scheduler['wait_homerun'])

    def test_dead_worker_with_launched_actions(self):
        self.satellite.add_actions(self.make_actions(), 3)
        dead, alive = self.satellite.workers
        self.take(dead)
        self.satellite.workers[dead].alive = False
        self.satellite.check_and_del_zombie_workers()
        # The check runs again, but neither the notification nor the event handler
        queued = [id for worker_id in self.satellite.workers for id in self.queued(worker_id)]
        self.assertEqual([0, 1, 3, 5], sorted(queued))
        lost = {a.id: a for a in self.scheduler['wait_homerun']}
        self.assertEqual({2, 4}, set(lost))
        for action in lost.values():
            self.assertEqual(('done', 3), (action.status, action.exit_status))
            self.assertIn('died', action.output)
            self.assertGreater(action.check_time, 0)
        self.assertEqual({0, 1, 3, 5}, set(self.scheduler['actions']))

    def test_results_given_before_the_death_are_kept(self):
        self.satellite.add_actions(self.make_actions(), 3)
        dead, alive = self.satellite.workers
        for action in self.take(dead):
            action.status, action.output = 'done', 'real output'
            self.satellite.returns_queue.put(action)
        self.satellite.workers[dead].alive = False
        self.satellite.check_and_del_zombie_workers()
        self.assertEqual({0: 'real output', 2: 'real output', 4: 'real output'},
                         {a.id: a.output for a in self.scheduler['wait_homerun']})
        self.assertEqual({1, 3, 5}, set(self.scheduler['actions']))

    def test_check_that_kills_its_worker_runs_only_twice(self):
        self.satellite.max_workers = 1
        self.satellite.workers.clear()
        self.satellite.q_by_mod['fork'].clear()
        self.satellite.adjust_worker_number_by_load()
        self.satellite.add_actions([make_check(7)], 3)
        for launched_again in (True, False):
            worker_id, = self.satellite.workers
            self.assertEqual([7], [a.id for a in self.take(worker_id)])
            self.satellite.workers[worker_id].alive = False
            self.satellite.check_and_del_zombie_workers()
            self.assertEqual(launched_again, 7 in self.scheduler['actions'])
        lost, = self.scheduler['wait_homerun']
        self.assertEqual((7, 'done', 3), (lost.id, lost.status, lost.exit_status))

    def test_action_that_never_comes_back_is_taken_again(self):
        self.satellite.add_actions([make_check(0)], 3)
        worker_id = self.scheduler['actions'][0].worker_id
        self.scheduler['actions'][0].queued_at -= 10000
        # A long queue is not a loss
        self.satellite.add_actions([make_check(0)], 3)
        self.assertEqual([0], self.queued(worker_id))
        # But here the worker has lost it
        self.take(worker_id)
        self.satellite.add_actions([make_check(0)], 3)
        self.assertEqual([0], self.queued(worker_id))

    def test_action_without_any_worker_can_be_given_again(self):
        self.satellite.q_by_mod['fork'].clear()
        self.satellite.add_actions([make_check(0)], 3)
        self.assertEqual({}, self.scheduler['actions'])
        self.satellite.adjust_worker_number_by_load()
        self.satellite.add_actions([make_check(0)], 3)
        self.assertEqual([0], self.queued(self.scheduler['actions'][0].worker_id))

    def test_late_result_is_dropped(self):
        self.satellite.add_actions([make_check(0)], 3)
        action, = self.take(self.scheduler['actions'][0].worker_id)
        # The scheduler was restarted
        self.scheduler['actions'].clear()
        self.satellite.returns_queue.put(action)
        # And this one belongs to a scheduler that the arbiter took away from us
        other = make_check(1)
        other.sched_id = 99
        self.satellite.returns_queue.put(other)
        self.satellite.get_workers_results()
        self.assertEqual([], self.scheduler['wait_homerun'])

    def test_results_are_sent_to_the_other_schedulers_when_one_is_down(self):
        satellite = self.satellite
        satellite.pynag_con_init = mock.Mock()
        for sched_id in (4, 5):
            satellite.schedulers[sched_id] = dict(self.scheduler, wait_homerun=[], actions={})
        for sched_id, scheduler in satellite.schedulers.items():
            scheduler['con'] = mock.Mock()
            scheduler['con'].post.return_value = 'true'
        # Nothing to send
        satellite.do_manage_returns()
        for scheduler in satellite.schedulers.values():
            scheduler['con'].post.assert_not_called()
        satellite.pynag_con_init.assert_not_called()

        for sched_id in (3, 4):
            satellite.schedulers[sched_id]['wait_homerun'].append(make_check(sched_id))
        satellite.schedulers[3]['con'].post.side_effect = HTTPException('down')
        satellite.do_manage_returns()
        satellite.pynag_con_init.assert_called_once_with(3)
        self.assertEqual([1, 0, 0], [len(s['wait_homerun']) for s in satellite.schedulers.values()])
        self.assertEqual([1, 1, 0], [s['con'].post.call_count
                                     for s in satellite.schedulers.values()])

    def test_passive_satellite(self):
        """The scheduler gives the actions and takes the results"""
        satellite, interface = self.satellite, self.satellite.scheduler_interface
        satellite.results_batch = 4
        interface.push_actions(self.make_actions(), '3')
        # No answer to the scheduler, that sends the same actions again
        interface.push_actions(self.make_actions(), '3')
        self.assertEqual([], pickle.loads(interface.get_returns('3')))
        for worker_id in list(satellite.workers):
            for action in self.take(worker_id):
                action.status = 'done'
                satellite.manage_action_return(action)
        batches = [[a.id for a in pickle.loads(interface.get_returns('3'))] for _ in range(3)]
        self.assertEqual([4, 2, 0], [len(batch) for batch in batches])
        self.assertEqual(list(range(6)), sorted(batches[0] + batches[1]))
        self.assertEqual({}, self.scheduler['actions'])

    def test_passive_satellite_without_configuration(self):
        """It has just started, and the scheduler already sends actions"""
        self.satellite.schedulers.clear()
        interface = self.satellite.scheduler_interface
        self.assert_not_taken('3')
        self.assertEqual([], pickle.loads(interface.get_returns('3')))

    def assert_not_taken(self, *args):
        with self.assertRaises(bottle.HTTPError) as error:
            self.satellite.scheduler_interface.push_actions(self.make_actions(), *args)
        self.assertEqual(503, error.exception.status_code)

    def test_passive_satellite_with_the_previous_scheduler(self):
        """It was frozen, or it is no longer in the configuration, but it still runs"""
        interface = self.satellite.scheduler_interface
        self.assert_not_taken('3', 40)
        self.assertEqual({}, self.scheduler['actions'])
        # The one that replaced it
        interface.push_actions([make_check(0)], '3', 41)
        action, = self.take(self.scheduler['actions'][0].worker_id)
        self.satellite.manage_action_return(action)
        # The arguments of a GET are texts
        self.assertEqual([], pickle.loads(interface.get_returns('3', '40')))
        self.assertEqual([0], [a.id for a in pickle.loads(interface.get_returns('3', '41'))])

    def test_passive_satellite_without_worker(self):
        """The scheduler keeps the actions, and gives them once the workers are launched"""
        self.satellite.q_by_mod = {'fork': {}}
        self.assert_not_taken('3', 41)
        self.assertEqual({}, self.scheduler['actions'])
        self.satellite.adjust_worker_number_by_load()
        self.satellite.scheduler_interface.push_actions(self.make_actions(), '3', 41)
        self.assertEqual(set(range(6)), set(self.scheduler['actions']))

    def test_result_for_the_previous_scheduler(self):
        """Two schedulers started in the same second give the same ids"""
        self.satellite.add_actions([make_check(0)], 3)
        old, = self.take(self.scheduler['actions'][0].worker_id)
        self.scheduler['actions'].clear()
        self.satellite.add_actions([make_check(0)], 3)
        new, = self.take(self.scheduler['actions'][0].worker_id)
        self.satellite.manage_action_return(old)
        self.assertEqual([], self.scheduler['wait_homerun'])
        self.satellite.manage_action_return(new)
        self.assertEqual([new], self.scheduler['wait_homerun'])

    def test_broks_of_the_arbiter_without_configuration(self):
        """A spare broker does not read them"""
        satellite = self.satellite
        satellite.arbiter_broks, satellite.arbiter_broks_lock = [], threading.Lock()
        with mock.patch.object(IForArbiter, 'MAX_ARBITER_BROKS', 5):
            for first in range(0, 12, 3):
                satellite.interface.push_broks(list(range(first, first + 3)))
        self.assertEqual([7, 8, 9, 10, 11], satellite.arbiter_broks)

    def test_statistics_for_debug_are_not_computed_for_nothing(self):
        satellite = self.satellite
        satellite.cur_conf, satellite.passive = {}, True
        satellite.timeout, satellite.polling_interval = 0, 1
        satellite.modules_manager = mock.Mock(instances=[])
        satellite.modules_manager.get_external_from_queues.return_value = []
        satellite.check_memory_usage = lambda: None
        satellite.get_returns_queue_len = mock.Mock(return_value=0)
        for level, calls in ((logging.INFO, 0), (logging.DEBUG, 2)):
            with mock.patch.object(logger, 'isEnabledFor', lambda asked: asked >= level):
                satellite.timeout = 0
                satellite.do_loop_turn()
            # One per worker
            self.assertEqual(calls, satellite.get_returns_queue_len.call_count)

    def test_scheduler_restarted_during_a_new_configuration(self):
        """The new configuration of the arbiter must not hide the restart."""
        satellite = self.satellite
        satellite.schedulers.clear()
        for running_id, expected in (('10.1', 1), ('10.1', 1), ('20.2', 0)):
            satellite.new_conf = get_conf()
            with mock.patch('shinken.satellite.HTTPClient') as http_client:
                http_client.return_value.get.return_value = running_id
                satellite.setup_new_conf()
                satellite.pynag_con_init(3)
            if running_id == '10.1' and not satellite.schedulers[3]['actions']:
                satellite.add_actions([make_check(0)], 3)
                satellite.schedulers[3]['wait_homerun'].append(make_check(1))
            self.assertEqual(expected, len(satellite.schedulers[3]['wait_homerun']))
            self.assertEqual(expected, len(satellite.schedulers[3]['actions']))

    def test_scheduler_that_is_stopped_does_not_fill_the_log(self):
        """It is called at each turn, two times when results wait"""
        satellite = self.satellite
        satellite.assign_to_a_queue = mock.Mock()
        self.scheduler.update(uri='http://192.0.2.1:7768/', running_id=0, timeout=3,
                              data_timeout=120, hard_ssl_name_check=False,
                              wait_homerun=[make_check(1)])
        clock = [10 ** 6]
        with mock.patch('shinken.satellite.load_objects', return_value=[]), \
                mock.patch('shinken.satellite.HTTPClient') as http_client, \
                mock.patch('time.monotonic', lambda: clock[0]), \
                mock.patch.multiple(logger, info=mock.DEFAULT, warning=mock.DEFAULT,
                                    error=mock.DEFAULT) as log:
            def turns(count, error=None):
                con = http_client.return_value
                con.get.side_effect = con.post.side_effect = error
                con.get.return_value, con.post.return_value = '10.0', True
                for method in log.values():
                    method.reset_mock()
                for _ in range(count):
                    clock[0] += 1
                    satellite.do_manage_returns()
                    satellite.do_get_new_actions()
                return [log[level].call_count for level in ('info', 'warning', 'error')]
            stopped = HTTPException('Connection refused')
            self.assertEqual([1, 1, 0], turns(60, stopped))
            self.assertEqual([1, 1, 0], turns(59, stopped))
            self.assertEqual(1, len(self.scheduler['wait_homerun']))
            # The next stop is said at once, even some seconds later
            self.assertEqual([1, 0, 0], turns(3))
            self.assertIn('Connection OK', log['info'].call_args.args[0])
            self.assertEqual([], self.scheduler['wait_homerun'])
            self.assertEqual([1, 1, 0], turns(3, stopped))

    def finish(self, action_id, sched_id):
        """The worker gives the result of an action that has this configuration id."""
        for worker_id in self.satellite.workers:
            for msg in list(self.satellite.q_by_mod['fork'][worker_id].queue):
                action = msg.get_data()
                if (action.id, action.sched_id) == (action_id, sched_id):
                    self.satellite.q_by_mod['fork'][worker_id].queue.remove(msg)
                    # Another process had it
                    self.satellite.manage_action_return(pickle.loads(pickle.dumps(action)))

    def given(self, con):
        """The ids of the results received by a scheduler."""
        return sorted(result.id for call in con.post.call_args_list
                      for result in call.args[1]['results'])

    def test_running_actions_of_a_scheduler_that_changes_its_id(self):
        """After a reload, a scheduler has first two ids for us. Without the results of the
        actions that it gave us with the old one, it runs the checks again after 5 minutes and
        sends the notifications twice"""
        satellite = self.satellite
        con = self.scheduler['con'] = mock.Mock()
        satellite.add_actions([make_check(0), with_id(Notification(command='x'), 1),
                               with_id(EventHandler('x'), 2)], 3)
        # Its configuration has now another id
        satellite.schedulers[4] = dict(self.scheduler, actions={}, wait_homerun=[])
        self.finish(0, 3)
        satellite.interface.remove_from_conf('3')
        self.assertEqual([4], list(satellite.schedulers))
        self.finish(1, 3)
        satellite.do_manage_returns()
        self.assertEqual([0, 1], self.given(con))
        satellite.do_manage_returns()
        self.finish(2, 3)
        satellite.do_manage_returns()
        self.assertEqual([0, 1, 2], self.given(con))
        self.assertEqual([], satellite.previous_schedulers)

    def test_running_actions_when_two_schedulers_exchange_their_ids(self):
        satellite = self.satellite
        satellite.schedulers.clear()
        cons = {}

        def connect(uri, **kwargs):
            cons[uri] = con = mock.Mock()
            con.get.return_value = '10.1'
            return con

        def new_conf(address):
            satellite.new_conf = get_conf()
            satellite.new_conf['schedulers'][3]['address'] = address
            satellite.setup_new_conf()

        with mock.patch('shinken.satellite.HTTPClient', side_effect=connect):
            new_conf('192.0.2.1')
            satellite.add_actions([make_check(0), make_check(1)], 3)
            new_conf('192.0.2.2')
            first, second = cons['http://192.0.2.1:7768/'], cons['http://192.0.2.2:7768/']
            # The same id, but not the same check
            satellite.add_actions([make_check(1)], 3)
            self.finish(0, 3)
            satellite.do_manage_returns()
            self.assertEqual(([0], []), (self.given(first), self.given(second)))
            self.finish(1, 3)
            satellite.do_manage_returns()
            self.assertEqual(([0, 1], [1]), (self.given(first), self.given(second)))
            self.assertEqual([], satellite.previous_schedulers)

    def test_same_scheduler_given_again(self):
        """The arbiter restarted for example. Before our next request to this scheduler, we stop,
        or its configuration is given to another one"""
        satellite = self.satellite
        satellite.schedulers.clear()

        def new_conf(address='192.0.2.1'):
            satellite.new_conf = get_conf()
            satellite.new_conf['schedulers'][3]['address'] = address
            satellite.setup_new_conf()

        with mock.patch('shinken.satellite.HTTPClient') as client:
            con = client.return_value
            con.get.return_value = '10.1'
            con.post.return_value = True
            new_conf()
            satellite.add_actions([make_check(0)], 3)
            new_conf()
            # Its result only comes when we stop
            satellite.interrupted = True
            satellite.get_workers_results = lambda: self.finish(0, 3)
            satellite.do_loop_turn()
            satellite.give_last_results()
            self.assertEqual([0], self.given(con))

            satellite.interrupted = False
            for take_away in (lambda: satellite.interface.remove_from_conf('3'),
                              lambda: new_conf('192.0.2.2')):
                new_conf()
                satellite.add_actions([make_check(1)], 3)
                new_conf()
                self.finish(1, 3)
                take_away()
                satellite.manage_returns()
                self.assertEqual([], satellite.previous_schedulers)

    def test_running_actions_of_a_dead_scheduler(self):
        """It was replaced: we do not wait for it"""
        satellite = self.satellite
        con = self.scheduler['con'] = mock.Mock()
        con.post.side_effect = HTTPException('down')
        satellite.add_actions([make_check(0), make_check(1)], 3)
        satellite.interface.remove_from_conf('3')
        self.finish(0, 3)
        satellite.do_manage_returns()
        self.assertEqual([], satellite.previous_schedulers)
        self.finish(1, 3)
        satellite.do_manage_returns()
        self.assertEqual(1, con.post.call_count)

    def test_running_actions_of_a_spare_that_gives_the_work_back(self):
        """The mail is sent: without its result, the scheduler gives the notification to the
        master a few minutes later, and it is sent again"""
        satellite = self.satellite
        con = self.scheduler['con'] = mock.Mock()
        satellite.add_actions([with_id(Notification(command='x'), id) for id in (0, 1)], 3)
        satellite.interface.wait_new_conf()
        self.assertEqual({}, satellite.what_i_managed())
        turns = iter([lambda: self.finish(0, 3), lambda: None, lambda: self.finish(1, 3),
                      lambda: setattr(satellite, 'interrupted', True)])

        def handle_requests(timeout):
            next(turns)()
            return 0, [], 0

        satellite.handleRequests = handle_requests
        satellite.do_loop_turn()
        self.assertEqual([0, 1], self.given(con))
        self.assertEqual([], list(turns))

    def test_removed_scheduler_whose_actions_never_come_back(self):
        satellite = self.satellite
        satellite.add_actions([make_check(0)], 3)
        satellite.interface.remove_from_conf('3')
        satellite.do_manage_returns()
        self.assertEqual(1, len(satellite.previous_schedulers))
        # Its worker is dead
        satellite.q_by_mod['fork'].clear()
        satellite.do_manage_returns()
        self.assertEqual([], satellite.previous_schedulers)

    def test_two_runs_of_a_scheduler_do_not_give_the_same_ids(self):
        first_ids = []
        for start in (1700000000, 1700000060):
            # A new process starts at 0
            with mock.patch.object(Action, 'id', 0), \
                    mock.patch('shinken.daemons.schedulerdaemon.time.time', return_value=start):
                Shinken('', False, False, False, '', '')
                first_ids.append(Check('scheduled', 'x', None, 0).id)
        self.assertGreater(first_ids[0], 0)
        self.assertGreater(first_ids[1], first_ids[0] + 1000 * 60)


@unittest.skipUnless(hasattr(os, 'fork'), 'POSIX only')
class TestKilledWorker(unittest.TestCase):
    """With real worker processes and real commands."""

    def start_satellite(self, max_workers=1):
        satellite = make_satellite(max_workers)
        satellite.manager = multiprocessing.Manager()
        self.addCleanup(satellite.manager.shutdown)
        satellite.returns_queue = satellite.manager.Queue()
        satellite.adjust_worker_number_by_load()

        def kill_workers():
            # A SIGTERM received just after the fork would be ignored
            for process in multiprocessing.active_children():
                if process in [w._process for w in satellite.workers.values()]:
                    process.kill()
                    process.join(5)
        self.addCleanup(kill_workers)
        return satellite

    def get_results(self, satellite, number):
        returned = satellite.schedulers[3]['wait_homerun']
        deadline = real_clock() + 20
        while len(returned) < number and real_clock() < deadline:
            satellite.get_workers_results()
            real_sleep(0.05)
        results = list(returned)
        del returned[:]
        self.assertEqual(number, len(results))
        return results

    def test_killed_worker(self):
        satellite = self.start_satellite(max_workers=2)
        workdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, workdir)

        # Each command writes one line when it starts. The ids are even: same worker
        command = 'echo x >> %s/%%s; sleep 2' % workdir
        actions = [make_check(0, command % 'check'),
                   with_id(Notification(command=command % 'notification'), 2),
                   with_id(EventHandler(command % 'handler'), 4)]
        satellite.add_actions(actions, 3)
        victim, = {a.worker_id for a in satellite.schedulers[3]['actions'].values()}

        def runs():
            return {name: len(open(os.path.join(workdir, name)).read().split())
                    for name in os.listdir(workdir)}
        deadline = real_clock() + 20
        while len(runs()) < 3 and real_clock() < deadline:
            real_sleep(0.05)
        os.kill(satellite.workers[victim]._process.pid, signal.SIGKILL)
        satellite.workers[victim]._process.join(5)
        satellite.check_and_del_zombie_workers()

        returned = satellite.schedulers[3]['wait_homerun']
        while len(returned) < 3 and real_clock() < deadline:
            satellite.get_workers_results()
            real_sleep(0.05)
        self.assertEqual({'check': 2, 'notification': 1, 'handler': 1}, runs())
        self.assertEqual({0: 0, 2: 3, 4: 3}, {a.id: a.exit_status for a in returned})
        self.assertEqual({}, satellite.schedulers[3]['actions'])

    def test_new_values_for_the_running_workers(self):
        satellite = self.start_satellite()

        def output(id):
            command = "date +%Z; head -c 500 /dev/zero | tr '\\0' x"
            satellite.add_actions([make_check(id, command)], 3)
            return self.get_results(satellite, 1)[0]
        self.assertEqual(500, len(output(0).long_output))
        worker, = satellite.workers.values()
        pid = worker._process.pid
        satellite.schedulers[3].update(address='192.0.2.1', port=7768, running_id=1)
        satellite.new_conf = get_conf(max_plugins_output_length=100, processes_by_worker=2,
                                      use_timezone='Pacific/Chatham')
        with mock.patch.dict(os.environ), mock.patch('shinken.satellite.HTTPClient'):
            satellite.setup_new_conf()
        time.tzset()
        # Read at the end of a turn
        result = output(2)
        deadline = real_clock() + 20
        while len(result.long_output) == 500 and real_clock() < deadline:
            result = output(result.id + 2)
        self.assertEqual(100, len(result.output + '\n' + result.long_output))
        self.assertIn(result.output, ('+1245', '+1345'))
        # No more than two at the same time now
        satellite.add_actions([make_check(id, 'date +%s.%N; sleep 0.5; date +%s.%N')
                               for id in range(1000, 1012, 2)], 3)
        moments = []
        for result in self.get_results(satellite, 6):
            moments += [(float(result.output), 1), (float(result.long_output), -1)]
        running = 0
        for _, change in sorted(moments):
            running += change
            self.assertLessEqual(running, 2)
        # Still the same process
        self.assertEqual([pid], [w._process.pid for w in satellite.workers.values()])

    def test_less_workers(self):
        satellite = self.start_satellite(max_workers=3)
        satellite.add_actions([make_check(id, 'sleep 1.5; echo OK') for id in range(6)], 3)
        real_sleep(0.7)
        satellite.max_workers = 1
        satellite.adjust_worker_number_by_load()
        # They are not stopped before the end of their checks
        satellite.check_and_del_zombie_workers()
        self.assertEqual(3, len(satellite.workers))
        # Nor taken again when the scheduler gives them again: a notification would leave twice
        satellite.add_actions([make_check(id, 'echo twice') for id in range(6)], 3)
        self.assertEqual({'sleep 1.5; echo OK'},
                         {a.command for a in satellite.schedulers[3]['actions'].values()})
        # And get no new ones
        satellite.add_actions([make_check(id, 'echo OK') for id in range(6, 12)], 3)
        first, = satellite.q_by_mod['fork']
        self.assertEqual({first}, {satellite.schedulers[3]['actions'][id].worker_id
                                   for id in range(6, 12)})
        self.assertEqual(['OK'] * 12, [a.output for a in self.get_results(satellite, 12)])
        with self.assertLogs(logger, 'INFO') as logs:
            satellite.check_and_del_zombie_workers()
        self.assertNotIn('unexpectedly', str(logs.output))
        self.assertEqual([first], list(satellite.workers))
        self.assertEqual({}, satellite.retired_workers)
        # One more again
        satellite.max_workers = 2
        satellite.adjust_worker_number_by_load()
        self.assertEqual(2, len(satellite.workers))

    def test_retired_worker_that_works_for_a_removed_scheduler(self):
        """It was stopped at once: the check was run again some minutes later"""
        satellite = self.start_satellite(max_workers=2)
        satellite.add_actions([make_check(id, 'sleep 1; echo OK') for id in range(2)], 3)
        previous = satellite.schedulers[3]
        con = previous['con'] = mock.Mock()
        con.post.return_value = True
        deadline = real_clock() + 20
        while any(not q.empty() for q in satellite.q_by_mod['fork'].values()) \
                and real_clock() < deadline:
            real_sleep(0.05)
        satellite.interface.remove_from_conf('3')
        satellite.max_workers = 1
        satellite.adjust_worker_number_by_load()
        while satellite.previous_schedulers and real_clock() < deadline:
            satellite.check_and_del_zombie_workers()
            satellite.get_workers_results()
            satellite.do_manage_returns()
            real_sleep(0.05)
        results = [a for call in con.post.call_args_list for a in call.args[1]['results']]
        self.assertEqual({0: 'OK', 1: 'OK'}, {a.id: a.output for a in results})
        satellite.check_and_del_zombie_workers()
        self.assertEqual({}, satellite.retired_workers)
        self.assertEqual(1, len(satellite.workers))

    def test_worker_of_a_removed_scheduler_that_dies(self):
        """Without any result, the scheduler sends the notification again"""
        satellite = self.start_satellite()
        satellite.add_actions([with_id(Notification(command='sleep 5'), 1),
                               make_check(2, 'sleep 5')], 3)
        con = satellite.schedulers[3]['con'] = mock.Mock()
        satellite.interface.remove_from_conf('3')
        worker, = satellite.workers.values()
        deadline = real_clock() + 20
        while not satellite.q_by_mod['fork'][worker.id].empty() and real_clock() < deadline:
            real_sleep(0.05)
        worker._process.kill()
        worker._process.join(5)
        satellite.check_and_del_zombie_workers()
        satellite.do_manage_returns()
        (result,), = [call.args[1]['results'] for call in con.post.call_args_list]
        self.assertEqual((1, 3), (result.id, result.exit_status))
        self.assertEqual([], satellite.previous_schedulers)

    def test_retired_worker_that_dies(self):
        satellite = self.start_satellite(max_workers=2)
        satellite.add_actions([make_check(id, 'sleep 1; echo OK') for id in range(4)], 3)
        satellite.max_workers = 1
        satellite.adjust_worker_number_by_load()
        retired, = satellite.retired_workers
        satellite.workers[retired]._process.kill()
        satellite.workers[retired]._process.join(5)
        satellite.check_and_del_zombie_workers()
        self.assertEqual({}, satellite.retired_workers)
        self.assertEqual(['OK'] * 4, [a.output for a in self.get_results(satellite, 4)])


if __name__ == '__main__':
    unittest.main()
