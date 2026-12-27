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

"""The main loop of the arbiter must go on whatever the other daemons answer."""

import unittest
from unittest import mock

from shinken_test import time_hacker  # noqa: F401 (sets the paths)

from shinken.brok import Brok
from shinken.daemon import Daemon
from shinken.daemons.arbiterdaemon import Arbiter
from shinken.log import logger
from shinken.misc.regenerator import Regenerator
from shinken.objects.brokerlink import BrokerLink, BrokerLinks
from shinken.objects.pollerlink import PollerLinks
from shinken.objects.reactionnerlink import ReactionnerLinks
from shinken.objects.receiverlink import ReceiverLinks
from shinken.objects.schedulerlink import SchedulerLink, SchedulerLinks


class Broker(BrokerLink):
    """A link to a broker that takes the broks, or not."""

    def __init__(self, name='broker-1', **params):
        super().__init__(dict(broker_name=name, address='192.0.2.1', manage_arbiters='1', **params))
        self.fill_default()
        self.accepts = True
        self.received = []
        self.managed_confs = {0: 1}

    def push_broks(self, broks):
        self.received.append([brok.data for brok in broks])
        assert len(self.received) < 100, 'the arbiter never leaves this loop'
        if callable(self.accepts):
            return self.accepts()
        return self.accepts


class TestSecretProblem(unittest.TestCase):
    """What the health check of the arbiter says."""

    def setUp(self):
        self.addCleanup(setattr, logger, 'handlers', list(logger.handlers))
        self.arbiter = Arbiter([''], False, False, False, False, None)
        # What each daemon says about its own secret
        patcher = mock.patch.object(Daemon, 'secret_problem', create=True, return_value='')
        patcher.start()
        self.addCleanup(patcher.stop)

    def refuse(self, broker, *seconds):
        """The problem seen after each of these times"""
        broker.secret_refused_since = 0
        for now in seconds:
            with mock.patch('time.monotonic', return_value=now):
                yield self.arbiter.secret_problem()

    def test_secret_problem(self):
        broker = Broker()
        self.assertEqual('', self.arbiter.secret_problem())
        self.arbiter.dispatcher = mock.Mock(elements=[broker], arbiters=[])
        self.assertEqual('', self.arbiter.secret_problem())
        # The time to change the secret of each daemon, and to start under Podman
        early, late = self.refuse(broker, 299, 301)
        self.assertEqual('', early)
        self.assertTrue(late.startswith('1 daemon(s) refuse its shared secret'), late)
        self.assertNotIn(broker.get_name(), late)
        # A spare arbiter that leads no more does not know
        self.arbiter.must_run = False
        self.assertEqual([''], list(self.refuse(broker, 1000)))


class TestPushBroks(unittest.TestCase):

    def setUp(self):
        self.addCleanup(setattr, logger, 'handlers', list(logger.handlers))
        self.arbiter = Arbiter([''], False, False, False, False, None)

    def push(self, *brokers):
        """One turn: what each broker was asked to take"""
        self.arbiter.conf.brokers = list(brokers)
        for broker in brokers:
            broker.received = []
        self.arbiter.push_broks_to_broker()
        return [broker.received for broker in brokers]

    def add_broks(self, first, last):
        for nb in range(first, last):
            brok = Brok('test', None)
            brok.data = nb
            self.arbiter.add(brok)

    def waiting(self):
        return [brok.data for brok in self.arbiter.broks]

    def test_broker_that_refuses(self):
        broker = Broker(broks_batch=2)
        self.add_broks(0, 5)
        broker.accepts = False
        self.assertEqual([[[0, 1]]], self.push(broker))
        self.add_broks(5, 7)
        self.assertEqual([[[0, 1]]], self.push(broker))
        self.assertEqual([0, 1, 2, 3, 4, 5, 6], self.waiting())
        broker.accepts = True
        self.assertEqual([[[0, 1], [2, 3], [4, 5], [6]]], self.push(broker))
        self.assertEqual([], self.waiting())
        self.assertEqual([[]], self.push(broker))

    def test_the_next_broker_takes_them(self):
        """The first one is not known as dead yet, then it is"""
        brokers = [Broker('broker-1'), Broker('broker-2')]
        brokers[0].accepts = False
        self.add_broks(0, 3)
        self.assertEqual([[[0, 1, 2]], [[0, 1, 2]]], self.push(*brokers))
        brokers[0].alive = False
        self.add_broks(3, 4)
        self.assertEqual([[], [[3]]], self.push(*brokers))
        self.assertEqual([], self.waiting())

    def test_spare_broker_that_waits(self):
        """It has no configuration, so no module: it would lose them"""
        spare, broker = Broker('broker-spare'), Broker('broker-1')
        spare.managed_confs = {}
        self.add_broks(0, 3)
        self.assertEqual([[], [[0, 1, 2]]], self.push(spare, broker))
        # For the first one that has a configuration
        broker.managed_confs = {}
        self.add_broks(3, 5)
        self.assertEqual([[], []], self.push(spare, broker))
        spare.managed_confs = {0: 2}
        self.assertEqual([[[3, 4]], []], self.push(spare, broker))

    def test_slow_broker(self):
        broker = Broker(broks_batch=1)
        clock = [1000.0]

        def slow():
            clock[0] += 1
            return True
        broker.accepts = slow
        self.add_broks(0, 10)
        with mock.patch('time.monotonic', lambda: clock[0]):
            self.assertEqual([[[0], [1], [2]]], self.push(broker))
            self.assertEqual([[[3], [4], [5]]], self.push(broker))

    def test_stop_during_a_push(self):
        broker = Broker(broks_batch=1)

        def stop():
            self.arbiter.interrupted = True
            return True
        broker.accepts = stop
        self.add_broks(0, 10)
        self.assertEqual([[[0]]], self.push(broker))

    def test_backlog_is_bounded(self):
        broker = Broker()
        broker.alive = False
        with mock.patch.object(Arbiter, 'MAX_WAITING_BROKS', 10), \
                mock.patch('shinken.misc.common.logger') as log, \
                mock.patch('shinken.misc.common._full_queues.last_times', {}):
            self.add_broks(0, 10)
            self.assertEqual([[]], self.push(broker))
            log.warning.assert_not_called()
            for nb in range(10, 15):
                self.add_broks(nb, nb + 1)
                self.push(broker)
            self.assertEqual(list(range(5, 15)), self.waiting())
            self.assertEqual(1, log.warning.call_count)

    def test_no_broker_for_the_arbiter(self):
        broker = Broker()
        broker.manage_arbiters = False
        self.add_broks(0, 10)
        self.assertEqual([[]], self.push(broker))
        self.assertEqual([], self.waiting())


class TestDaemonsOfBroker(unittest.TestCase):
    """Livestatus shows the daemons that the arbiter gave to its broker."""

    def setUp(self):
        self.addCleanup(setattr, logger, 'handlers', list(logger.handlers))
        self.arbiter = Arbiter([''], False, False, False, False, None)
        self.brokers = [Broker('broker-1'), Broker('broker-2')]
        self.brokers[1].managed_confs = {}
        conf = self.arbiter.conf
        conf.brokers, conf.schedulers = BrokerLinks(self.brokers), SchedulerLinks([
            SchedulerLink({'scheduler_name': 'scheduler-%d' % i}) for i in (1, 2)])
        conf.pollers, conf.reactionners = PollerLinks([]), ReactionnerLinks([])
        conf.receivers = ReceiverLinks([])
        self.clock = [1000.0]
        patcher = mock.patch('time.monotonic', lambda: self.clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)

    def sent(self):
        self.arbiter.refresh_daemons_of_broker()
        broks, self.arbiter.broks = self.arbiter.broks, []
        return [brok.type for brok in broks]

    DAEMONS = (['daemon_names'] + ['initial_broker_status'] * 2
               + ['initial_scheduler_status'] * 2)

    def test_one_broker(self):
        self.assertEqual(self.DAEMONS, self.sent())
        self.assertEqual([], self.sent())
        # Maybe its livestatus module was restarted
        self.clock[0] += 61
        self.assertEqual(self.DAEMONS, self.sent())
        self.assertEqual([], self.sent())

    def test_broker_that_was_restarted(self):
        self.sent()
        with mock.patch('shinken.objects.satellitelink.HTTPClient'):
            self.assertTrue(self.brokers[0].put_conf({}))
        self.assertEqual(self.DAEMONS, self.sent())

    def test_failover(self):
        self.sent()
        self.brokers[0].alive = False
        self.assertEqual([], self.sent())
        self.brokers[1].managed_confs = {0: 1}
        self.assertEqual(self.DAEMONS, self.sent())

    def test_livestatus_tables(self):
        """What the regenerator has, after a restart of the arbiter without some daemons"""
        regenerator = Regenerator()

        def names():
            self.arbiter.refresh_daemons_of_broker()
            for brok in self.arbiter.broks:
                brok.prepare()
                regenerator.manage_brok(brok)
            self.arbiter.broks = []
            return [sorted(link.get_name() for link in links)
                    for links in (regenerator.brokers, regenerator.schedulers,
                                  regenerator.pollers)]
        self.assertEqual([['broker-1', 'broker-2'], ['scheduler-1', 'scheduler-2'], []], names())
        self.brokers[0].daemons_sent_at = None
        self.arbiter.conf.brokers = BrokerLinks(self.brokers[:1])
        self.arbiter.conf.schedulers = SchedulerLinks([
            SchedulerLink({'scheduler_name': 'scheduler-%d' % i}) for i in (3, 2)])
        self.assertEqual([['broker-1'], ['scheduler-2', 'scheduler-3'], []], names())


class TestGetExternalCommands(unittest.TestCase):

    def setUp(self):
        self.addCleanup(setattr, logger, 'handlers', list(logger.handlers))
        self.arbiter = Arbiter([''], False, False, False, False, None)
        clock = [1000.0]
        patcher = mock.patch('time.monotonic', lambda: clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.asked = []

        def get_external_commands(name):
            self.asked.append(name)
            clock[0] += 2
            return [name]
        self.sats = [mock.Mock(is_available=lambda: True,
                               get_external_commands=lambda i=i: get_external_commands(i))
                     for i in range(4)]
        conf = self.arbiter.conf
        conf.brokers, conf.receivers = self.sats[:2], self.sats[2:3]
        conf.pollers, conf.reactionners = self.sats[3:], []

    def test_slow_satellites(self):
        """There is no time for all of them at each turn: each one has its turn"""
        for expected in ([0, 1], [2, 3], [0, 1]):
            self.asked.clear()
            self.arbiter.get_external_commands_from_satellites()
            self.assertEqual(expected, self.asked)
        self.assertEqual([0, 1, 2, 3, 0, 1], self.arbiter.external_commands)

    def test_no_satellite(self):
        self.arbiter.conf.brokers = self.arbiter.conf.receivers = self.arbiter.conf.pollers = []
        self.arbiter.get_external_commands_from_satellites()
        self.assertEqual([], self.arbiter.external_commands)


if __name__ == '__main__':
    unittest.main()
