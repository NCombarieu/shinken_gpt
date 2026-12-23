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

"""Main loop of the broker, without any network."""

import base64
import pickle
import threading
import types
import unittest
import zlib
from collections import deque
from unittest import mock

from shinken.brok import Brok
from shinken.daemons.brokerdaemon import Broker
from shinken.external_command import ExternalCommand
from shinken.http_client import HTTPException, HTTPNobodyThere
from shinken.log import logger
from shinken.message import Message


def make_broker():
    broker = Broker('', False, False, False, '')
    broker.cur_conf = {}
    broker.new_conf = None
    broker.broks_batch = 0
    broker.modules_manager = mock.Mock(instances=[])
    broker.modules_manager.get_external_to_queues.return_value = []
    broker.modules_manager.get_external_from_queues.return_value = []
    broker.modules_manager.get_internal_instances.return_value = []
    broker.watch_for_new_conf = lambda timeout: None
    broker.check_memory_usage = lambda: None
    return broker


def make_broks(first, last):
    return [Brok('test', {'nb': nb}) for nb in range(first, last)]


class TestBrokerLoop(unittest.TestCase):

    def test_wait_for_a_new_configuration(self):
        """The arbiter puts back to sleep a spare broker when the master is back."""
        broker = make_broker()
        broker.wait_for_initial_conf = lambda: None
        for links in (broker.schedulers, broker.pollers, broker.reactionners, broker.receivers):
            links[1] = {'name': 'x'}
        broks = make_broks(0, 3)
        broker.add_broks_to_queue(broks)
        broker.interface.wait_new_conf()
        self.assertIsNone(broker.cur_conf)

        broker.do_loop_turn()

        for links in (broker.schedulers, broker.pollers, broker.reactionners, broker.receivers):
            self.assertEqual({}, links)
        self.assertIsInstance(broker.broks, deque)
        self.assertEqual(broks, list(broker.broks))
        self.assertFalse(broker.have_modules)
        broker.modules_manager.clear_instances.assert_called_once_with()

    def test_internal_modules_get_the_broks_in_order(self):
        broker = make_broker()
        received = []
        module = mock.Mock()
        module.manage_brok = lambda brok: received.append(brok.data['nb'])
        broker.modules_manager.get_internal_instances.return_value = [module]
        broker.add_broks_to_queue(make_broks(0, 5))
        broker.do_loop_turn()
        self.assertEqual([0, 1, 2, 3, 4], received)

    def test_broks_order_is_kept_when_the_modules_are_slow(self):
        broker = make_broker()
        received = []
        module = mock.Mock()
        broker.modules_manager.get_internal_instances.return_value = [module]
        clock = [1000.0]
        fake_time = types.SimpleNamespace(time=lambda: clock[0], monotonic=lambda: clock[0],
                                          sleep=lambda delay: None)

        def manage_brok(brok):
            received.append(brok.data['nb'])
            clock[0] += 0.4  # a turn stops after one second
        module.manage_brok = manage_brok

        broker.add_broks_to_queue(make_broks(0, 8))
        with mock.patch('shinken.daemons.brokerdaemon.time', fake_time):
            broker.do_loop_turn()
            self.assertEqual([0, 1, 2], received)
            # New ones come after the ones that were pushed back
            broker.add_broks_to_queue(make_broks(8, 10))
            for _ in range(4):
                broker.do_loop_turn()
        self.assertEqual(list(range(10)), received)

    def test_external_command_added_while_the_arbiter_takes_them(self):
        broker = make_broker()
        thread = threading.Thread(target=broker.add, args=(ExternalCommand('x'),), daemon=True)
        with broker.external_commands_lock:
            thread.start()
            thread.join(0.3)
            # Added now, it would go in the list that is being sent: lost
            self.assertEqual([], broker.get_external_commands())
        thread.join(5)
        self.assertEqual(1, len(broker.external_commands))

    def test_scheduler_taken_away_by_the_arbiter(self):
        broker = make_broker()
        received = []
        module = mock.Mock()
        module.manage_brok = received.append
        broker.modules_manager.get_internal_instances.return_value = [module]
        queue = mock.Mock()
        broker.modules_manager.get_external_to_queues.return_value = [queue]
        for sched_id in (0, 3):
            broker.schedulers[sched_id] = {'name': 'x', 'active': False}
        broker.do_loop_turn()
        broker.interface.remove_from_conf('3')
        # Broks that we already had: they come before
        broker.add_broks_to_queue(make_broks(0, 1))
        broker.do_loop_turn()
        broker.do_loop_turn()
        removed = {'instance_id': 3, 'removed': True}
        self.assertEqual([('test', {'nb': 0}), ('clean_all_my_instance_id', removed)],
                         [(brok.type, brok.data) for brok in received if brok.type != 'log'])
        sent = [brok for call in queue.put.call_args_list for brok in call[0][0]]
        self.assertEqual(received, sent)

    def test_what_i_managed_while_the_schedulers_change(self):
        broker = make_broker()
        broker.schedulers.update({i: {'push_flavor': i} for i in range(100)})

        class Scheduler(dict):
            """The main thread removes a scheduler during the call."""
            def __getitem__(self, key):
                broker.schedulers.pop(99, None)
                return dict.__getitem__(self, key)
        broker.schedulers[0] = Scheduler(push_flavor=0)
        managed = broker.interface.what_i_managed()
        self.assertEqual({i: i for i in range(99)}, {i: managed[i] for i in range(99)})

    def get_conf(self, schedulers=True):
        """A configuration, as sent by the arbiter: one link of each kind."""
        conf = dict.fromkeys(('statsd_host', 'statsd_prefix', 'statsd_pattern', 'statsd_types'), '')
        conf.update(broker_name='broker-1', broks_batch=0, statsd_enabled=False, statsd_port=8125,
                    statsd_interval=5, harakiri_threshold=None, use_timezone='NOTSET', modules=[],
                    satellitemap={'poller-1': {'address': '198.51.100.7', 'port': 17771}})
        result = {'global': conf}
        for port, kind in enumerate(('arbiter', 'scheduler', 'poller', 'reactionner', 'receiver')):
            result[kind + 's'] = {0: {
                'name': kind + '-1', 'address': '192.0.2.1', 'port': 7770 + port, 'active': True,
                'use_ssl': kind == 'receiver', 'hard_ssl_name_check': False, 'timeout': 3,
                'data_timeout': 120, 'instance_id': 0}}
        if not schedulers:
            result['schedulers'] = {}
        return result

    def test_each_link_keeps_its_own_running_id(self):
        broker = make_broker()
        # The broker takes the logs as broks, not after this test
        self.addCleanup(setattr, logger, 'handlers', list(logger.handlers))
        self.addCleanup(setattr, logger, 'name', logger.name)
        broker.aggressive_memory_management = False
        broker.pynag_con_init = mock.Mock()
        kinds = {'arbiters': broker.arbiters, 'schedulers': broker.schedulers,
                 'pollers': broker.pollers, 'reactionners': broker.reactionners,
                 'receivers': broker.receivers}

        # The first configuration of a broker may have no scheduler at all
        for conf in (self.get_conf(schedulers=False), self.get_conf()):
            broker.new_conf = conf
            broker.setup_new_conf()
        self.assertEqual({0}, {links[0]['running_id'] for links in kinds.values()})
        for number, links in enumerate(kinds.values()):
            links[0]['running_id'] = number
            links[0]['broks'].append('brok-%d' % number)

        broker.new_conf = self.get_conf()
        broker.setup_new_conf()
        for number, (kind, links) in enumerate(kinds.items()):
            self.assertEqual(number, links[0]['running_id'], kind)
            self.assertEqual(['brok-%d' % number], links[0]['broks'], kind)
        self.assertEqual('http://198.51.100.7:17771/', broker.pollers[0]['uri'])
        self.assertEqual('http://192.0.2.1:7773/', broker.reactionners[0]['uri'])
        self.assertEqual('https://192.0.2.1:7774/', broker.receivers[0]['uri'])


class FakeSchedulers:
    """The HTTP clients of the broker: what it asks, and the broks that it gets."""

    def __init__(self):
        self.broks = {}
        self.asked = []

    def __call__(self, uri, **options):
        client = mock.Mock()
        client.get = lambda path, args=None, wait=None: self.answer(uri, path)
        return client

    def answer(self, uri, path):
        if path == 'get_running_id':
            return '1797772940.84'
        if path == 'fill_initial_broks':
            self.asked.append(uri)
        if path == 'get_broks':
            return base64.b64encode(zlib.compress(pickle.dumps(self.broks.pop(uri, []))))
        return None

    def add_broks(self, uri, conf_id, *types):
        """Broks as a scheduler makes them: with the id of its configuration."""
        for brok_type in types:
            brok = Brok(brok_type, {'instance_id': conf_id})
            brok.instance_id = conf_id
            self.broks.setdefault(uri, []).append(brok)


class TestInstances(unittest.TestCase):
    """The id of a configuration is the only one that the broker uses.

    The arbiter gives the configurations to the schedulers in any order: these ids
    have nothing to do with the ranks of the schedulers in the configuration.
    """

    LEFT, RIGHT, SPARE = ('http://192.0.2.%d:7768/' % i for i in (1, 2, 3))
    RANKS = {LEFT: 0, RIGHT: 1, SPARE: 2}

    def setUp(self):
        self.schedulers = FakeSchedulers()
        patch = mock.patch('shinken.daemons.brokerdaemon.HTTPClient', self.schedulers)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(setattr, logger, 'handlers', list(logger.handlers))
        self.addCleanup(setattr, logger, 'name', logger.name)
        self.clock = [100000.0]
        self.broker = make_broker()
        self.broker.aggressive_memory_management = False
        module = mock.Mock()
        self.received = []
        module.manage_brok = self.received.append
        self.broker.modules_manager.get_internal_instances.return_value = [module]
        self.configure({0: self.RIGHT, 1: self.LEFT})

    def configure(self, uris, **others):
        """The arbiter sends us the configurations of these schedulers."""
        conf = dict.fromkeys(('statsd_host', 'statsd_prefix', 'statsd_pattern', 'statsd_types'), '')
        conf.update(broker_name='broker-1', broks_batch=0, statsd_enabled=False, statsd_port=8125,
                    statsd_interval=5, harakiri_threshold=None, use_timezone='NOTSET', modules=[],
                    satellitemap={})
        self.broker.new_conf = {
            'global': conf, 'arbiters': {}, 'pollers': {}, 'reactionners': {}, 'receivers': {},
            'schedulers': {conf_id: {
                'name': 'scheduler-%d' % self.RANKS[uri], 'address': uri[7:-6], 'port': 7768,
                'instance_id': self.RANKS[uri], 'active': True, 'push_flavor': 1234,
                'use_ssl': False, 'hard_ssl_name_check': False, 'timeout': 3, 'data_timeout': 120,
            } for conf_id, uri in uris.items()}}
        self.broker.new_conf.update(others)
        self.broker.setup_new_conf()

    def turn(self):
        """What the modules get in one turn: the type and the instance of each brok."""
        del self.received[:]
        self.broker.do_loop_turn()
        return [(brok.type, brok.data['instance_id']) for brok in self.received
                if brok.type != 'log']

    def test_the_broks_and_the_removal_have_the_same_id(self):
        self.schedulers.add_broks(self.RIGHT, 0, 'program_status')
        self.schedulers.add_broks(self.LEFT, 1, 'program_status')
        self.assertEqual([('program_status', 0), ('program_status', 1)], self.turn())
        self.broker.interface.remove_from_conf('1')
        self.assertEqual([('clean_all_my_instance_id', 1)], self.turn())

    def test_a_scheduler_that_is_down(self):
        link = self.broker.schedulers[1]
        self.broker.interface.scheduler_is_down('1')
        self.assertEqual({0: 1234, 1: 0}, self.broker.what_i_managed())
        # The modules keep its objects, and we do not wait for it
        link['last_connection'] = 0
        self.assertEqual([], self.turn())
        self.assertIsNone(link['con'])
        self.assertTrue(self.broker.have_modules)

        self.configure({1: self.LEFT})
        self.assertEqual({0: 1234, 1: 1234}, self.broker.what_i_managed())
        self.schedulers.add_broks(self.LEFT, 1, 'program_status')
        self.assertEqual([('program_status', 1)], self.turn())

        # It comes from the URL
        for unknown in ('7', 'junk'):
            self.broker.interface.scheduler_is_down(unknown)
        self.assertEqual({0, 1}, set(self.broker.schedulers))

    def test_a_scheduler_removed_while_it_is_down(self):
        self.turn()
        self.broker.interface.scheduler_is_down('1')
        self.assertEqual([], self.turn())
        self.broker.interface.remove_from_conf('1')
        self.assertEqual([('clean_all_my_instance_id', 1)], self.turn())

    def test_the_spare_continues_the_same_instance(self):
        self.configure({0: self.SPARE})
        self.schedulers.add_broks(self.SPARE, 0, 'program_status', 'initial_broks_done')
        self.assertEqual([('program_status', 0), ('initial_broks_done', 0)], self.turn())

    def test_a_module_asks_all_the_data_of_an_instance(self):
        self.assertEqual([self.RIGHT, self.LEFT], self.schedulers.asked)
        del self.schedulers.asked[:]
        for link in self.broker.schedulers.values():
            link['last_connection'] = 0
        # It only knows the id that it finds in the broks
        self.schedulers.add_broks(self.LEFT, 1, 'update_program_status')
        ((_, instance_id),) = self.turn()
        self.broker.add(Message(id=0, type='NeedData', data={'full_instance_id': instance_id}))
        self.turn()
        self.assertEqual([self.LEFT], self.schedulers.asked)

    def test_a_scheduler_that_still_runs_its_previous_configuration(self):
        """The arbiter exchanged the configurations of the two schedulers."""
        self.configure({0: self.LEFT, 1: self.RIGHT})
        self.schedulers.add_broks(self.RIGHT, 1, 'program_status', 'initial_host_status')
        self.schedulers.add_broks(
            self.LEFT, 1, 'clean_all_my_instance_id', 'program_status', 'initial_host_status',
            'initial_broks_done', 'update_program_status', 'host_check_result')
        self.schedulers.add_broks(self.LEFT, 0, 'program_status', 'initial_host_status')
        self.assertEqual(
            [('host_check_result', 1), ('program_status', 0), ('initial_host_status', 0),
             ('program_status', 1), ('initial_host_status', 1)], self.turn())

    def test_two_configurations_at_the_same_address(self):
        """The previous configuration of a scheduler is not taken away from us yet."""
        self.configure({0: self.LEFT})
        self.assertEqual({self.LEFT}, {link['uri'] for link in self.broker.schedulers.values()})
        # The first link that asks gets all the broks
        self.broker.schedulers = dict(reversed(self.broker.schedulers.items()))
        self.schedulers.add_broks(self.LEFT, 0, 'program_status', 'initial_host_status')
        self.assertEqual([('program_status', 0), ('initial_host_status', 0)], self.turn())

    def configure_satellites(self, number):
        """Each kind has this number of satellites. Return their addresses"""
        uris = []
        links = {}
        for kind in ('pollers', 'reactionners', 'receivers'):
            links[kind] = {}
            for i in range(number):
                uris.append('http://198.51.100.%d:7771/' % (len(uris) + 1))
                links[kind][i] = {'name': '%s-%d' % (kind, i), 'address': uris[-1][7:-6],
                                  'port': 7771, 'use_ssl': False, 'hard_ssl_name_check': False}
        self.configure({0: self.RIGHT, 1: self.LEFT}, **links)
        return uris

    def run_with(self, errors, seconds):
        """Return the dates when each daemon was asked, and the longest turn."""
        clock = self.clock
        pings = {}
        answer = self.schedulers.answer

        def answer_or_not(uri, path):
            if path == 'ping':
                pings.setdefault(uri, []).append(clock[0])
                if uri in errors:
                    error, delay = errors[uri]
                    clock[0] += delay
                    raise error
            return answer(uri, path)

        fake_time = types.SimpleNamespace(time=lambda: clock[0], monotonic=lambda: clock[0],
                                          sleep=lambda delay: None)
        longest = 0
        with mock.patch.object(self.schedulers, 'answer', answer_or_not), \
                mock.patch('shinken.daemons.brokerdaemon.time', fake_time):
            start = clock[0]
            while clock[0] < start + seconds:
                before = clock[0]
                self.broker.do_loop_turn()
                longest = max(longest, clock[0] - before)
                clock[0] += 1
        return pings, longest

    def test_silent_satellites(self):
        """Each one delayed the broks of the schedulers by three seconds, at each turn."""
        uris = self.configure_satellites(3)
        silent = {uri: (HTTPException('timeout'), 3) for uri in uris[1:]}
        pings, longest = self.run_with(silent, 600)
        self.assertEqual(3, longest)
        # Most of the turns wait for nobody: there were 20 of them, of 30 seconds
        for uri in (self.RIGHT, self.LEFT, uris[0]):
            self.assertGreater(len(pings[uri]), 200)
        for uri in silent:
            self.assertTrue(8 <= len(pings[uri]) <= 15, pings[uri])
            self.assertLess(max(b - a for a, b in zip(pings[uri], pings[uri][1:])), 75)

        # They answer again: a silence is not remembered
        self.run_with({}, 70)
        pings, _ = self.run_with({}, 10)
        self.assertEqual({10}, {len(pings[uri]) for uri in uris})
        pings, _ = self.run_with({uris[1]: silent[uris[1]]}, 16)
        self.assertEqual(2, len(pings[uris[1]]))

    def test_satellites_that_refuse_the_connection(self):
        """Nobody waits for them: one that starts is asked soon."""
        uris = self.configure_satellites(1)
        pings, _ = self.run_with({uri: (HTTPNobodyThere('refused'), 0) for uri in uris}, 100)
        self.assertEqual({20}, {len(pings[uri]) for uri in uris})

    def test_silent_satellites_in_a_new_configuration(self):
        """The objects of the schedulers are taken before any satellite is asked."""
        asked = []
        answer = self.schedulers.answer

        def answer_and_note(uri, path):
            asked.append((uri, path))
            return answer(uri, path)
        with mock.patch.object(self.schedulers, 'answer', answer_and_note):
            uris = self.configure_satellites(1)
            self.broker.do_loop_turn()
        first = min(asked.index((uri, 'ping')) for uri in uris)
        self.assertGreater(first, asked.index((self.LEFT, 'get_broks')))


if __name__ == '__main__':
    unittest.main()
