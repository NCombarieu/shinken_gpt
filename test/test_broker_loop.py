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

import threading
import types
import unittest
from collections import deque
from unittest import mock

from shinken.brok import Brok
from shinken.daemons.brokerdaemon import Broker
from shinken.external_command import ExternalCommand
from shinken.log import logger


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


if __name__ == '__main__':
    unittest.main()
