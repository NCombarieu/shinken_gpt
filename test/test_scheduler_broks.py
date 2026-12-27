#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""What a scheduler keeps for a broker that is stopped, or that restarts.

The alerts and the notifications are only in the broks of type 'log': the history of
Livestatus has no other source. The other broks are replaced by the full state.
"""

import base64
import copy
import pickle
import zlib
from collections import Counter
from unittest import mock

from conf_from_text import ConfFromText, unittest

from shinken.brok import Brok
from shinken.daemons.schedulerdaemon import IBroks

CONFIG = """
define host{
    use                     gen-host
    host_name               srv-1
}
define service{
    use                     gen-service
    host_name               srv-1
    service_description     ping
    max_check_attempts      1
}
"""


class TestBrokerHistory(ConfFromText):

    def setUp(self):
        self.load(CONFIG, 'log_initial_states=0\n')
        self.assert_correct()
        self.sched.conf.skip_initial_broks = False
        self.service = self.sched.services.find_srv_by_name_and_hostname('srv-1', 'ping')
        self.broks = IBroks(self.sched)

    def connect(self, broker='broker-1'):
        """A broker that starts, or whose module asks all the data again."""
        self.broks.fill_initial_broks(broker)

    def take(self, broker='broker-1'):
        broks = pickle.loads(zlib.decompress(base64.b64decode(self.broks.get_broks(broker))))
        for brok in broks:
            brok.prepare()
        return broks

    def alert(self, output):
        self.scheduler_loop(1, [[self.service, 2, output]])
        self.scheduler_loop(1, [[self.service, 0, 'fine']])

    @staticmethod
    def alerts(broks):
        """The output of the SERVICE ALERT lines, with their number"""
        lines = []
        for brok in broks:
            if brok.type == 'log':
                brok = copy.copy(brok)
                brok.prepare()
                lines.append(brok.data['log'].strip())
        return Counter(line.rpartition(';')[2] for line in lines
                       if 'SERVICE ALERT: srv-1;ping;CRITICAL' in line)

    def reload(self):
        conf = self.sched.conf
        self.sched.reset()
        self.sched.load_conf(conf)

    def test_restart_of_the_broker(self):
        self.connect()
        self.take()
        self.alert('while it is stopped')
        self.connect()
        broks = self.take()
        self.assertEqual({'while it is stopped': 1}, self.alerts(broks))
        # The old states are useless: it gets the current ones, once
        types = Counter(brok.type for brok in broks)
        self.assertEqual(0, types['service_check_result'])
        for brok_type in ('clean_all_my_instance_id', 'program_status', 'initial_host_status',
                          'initial_service_status', 'initial_broks_done'):
            self.assertEqual(1, types[brok_type], brok_type)
        self.assertEqual({}, self.alerts(self.take()))

    def test_connections_without_a_result(self):
        """The broker can fail between its two requests: the queue does not grow."""
        self.connect()
        state = len(self.sched.brokers['broker-1']['broks'])
        self.take()
        self.alert('one')
        for _ in range(3):
            self.connect()
        self.assertEqual({'one': 1}, self.alerts(self.sched.brokers['broker-1']['broks']))
        with mock.patch.object(self.sched, 'MAX_WAITING_LOGS', 20):
            for _ in range(100):
                self.connect()
        self.assertLessEqual(len(self.sched.brokers['broker-1']['broks']), state + 20)

    def test_two_brokers(self):
        for broker in ('broker-1', 'broker-2'):
            self.connect(broker)
            self.take(broker)
        self.alert('one')
        self.assertEqual({'one': 1}, self.alerts(self.take('broker-2')))
        self.connect('broker-1')
        self.assertEqual({'one': 1}, self.alerts(self.take('broker-1')))

    def test_reload_of_the_scheduler(self):
        """A reload also comes between the alert and the next request of the broker."""
        self.connect()
        self.take()
        self.alert('before')
        self.reload()
        self.assertEqual([], [brok for brok in self.sched.broks if brok.type != 'log'])
        self.assertEqual({'before': 1}, self.alerts(self.take()))
        self.assertEqual({}, self.alerts(self.take()))

    def test_reloads_while_the_broker_is_stopped(self):
        self.connect()
        self.take()
        self.alert('one')
        self.reload()
        self.reload()
        self.connect()
        self.assertEqual({'one': 1}, self.alerts(self.take()))
        self.reload()
        self.assertEqual({}, self.alerts(self.take()))

    def test_reload_before_the_first_broker(self):
        self.alert('one')
        self.reload()
        self.assertEqual({'one': 1}, self.alerts(self.take()))

    def test_broker_stopped_for_a_long_time(self):
        """The queue has a limit, for the states, and another one for the lines of log."""
        self.connect()
        self.take()
        queue = self.sched.brokers['broker-1']['broks']
        max_states = 5 * (len(self.sched.hosts) + len(self.sched.services))
        self.alert('first')
        for i in range(100):
            self.sched.add(Brok('service_check_result', {'nb': i}))
            self.alert('nb %d' % i)
        last = [brok for brok in queue if brok.type != 'log'][-max_states:]
        self.sched.clean_queues()
        self.assertEqual(last, [brok for brok in queue if brok.type != 'log'])
        self.assertEqual(101, len(self.alerts(queue)))

        with mock.patch.object(self.sched, 'MAX_WAITING_LOGS', 60):
            self.sched.clean_queues()
        logs = [brok for brok in queue if brok.type == 'log']
        self.assertEqual(61, len(logs))  # and a warning
        self.assertEqual({'nb %d' % i: 1 for i in range(71, 100)}, self.alerts(logs))
        self.connect()
        self.assertEqual({'nb %d' % i: 1 for i in range(71, 100)}, self.alerts(self.take()))


if __name__ == '__main__':
    unittest.main()
