#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Commands, Wait* headers and the network side of Livestatus.

From test_livestatus_trigger.py, test_wait_query.py and
test_livestatus_allowedhosts.py of mod-livestatus.
"""

import errno
import json
import queue
import shutil
import socket
import threading
import time

from shinken_modules import LivestatusTest, independent_checks
from shinken_test import time_hacker, unittest

from livestatus.livestatus_query import LiveStatusQuery
from livestatus.livestatus_wait_query import LiveStatusWaitQuery

from shinken.external_command import ExternalCommand

WAIT = ('GET hosts\nWaitObject: test_host_0\nWaitCondition: last_check >= %(now)d\n'
        'WaitTimeout: %(timeout)d\nWaitTrigger: check\nColumns: last_check state plugin_output\n'
        'Filter: host_name = test_host_0\nLocaltime: %(now)d\nOutputFormat: json\n'
        'ColumnHeaders: off\n')


class TestCommandsAndWait(LivestatusTest):

    def setUp(self):
        super(TestCommandsAndWait, self).setUp()
        self.host = self.find_host('test_host_0')
        self.router = self.find_host('test_router_0')
        self.svc = self.find_service('test_host_0', 'test_ok_0')
        independent_checks(self.host, self.router, self.svc)
        self.checks(2, (self.host, 0, 'UP'), (self.router, 0, 'UP'), (self.svc, 2, 'BAD'))

    def test_wait_then_query(self):
        output, _ = self.livestatus_broker.livestatus.handle_request(
            WAIT % {'now': time.time(), 'timeout': 10000})
        self.assertEqual([LiveStatusWaitQuery, LiveStatusQuery], [type(query) for query in output])

    def test_command_with_wait(self):
        time.sleep(1)
        now = int(time.time())
        command = '[%d] SCHEDULE_FORCED_HOST_CHECK;test_host_0;%d' % (now, now)
        output, _ = self.livestatus_broker.livestatus.handle_request(
            'COMMAND %s\n%s' % (command, WAIT % {'now': now, 'timeout': 10000}))
        wait, query = output
        self.assertEqual(command, self.livestatus_broker.from_q.get(timeout=5).cmd_line)
        self.assertFalse(wait.condition_fulfilled())
        time.sleep(1)
        self.assertFalse(wait.condition_fulfilled())
        self.checks(3, (self.host, 2, 'DOWN'))
        self.assertTrue(wait.condition_fulfilled())
        rows = list(query.launch_query())
        self.assertEqual(['test_host_0'], [host.host_name for host in rows])
        self.assertEqual('DOWN', rows[0].output)

    def test_negate(self):
        def fulfilled(request):
            output, _ = self.livestatus_broker.livestatus.handle_request(request)
            return output[0].condition_fulfilled()

        self.update_broker()
        negate = 'WaitConditionNegate:\n'
        # A condition that all the objects fulfil
        for table, condition in (('hosts\nWaitObject: test_host_0', 'WaitCondition: state = 0\n'),
                                 ('log', 'WaitCondition: time > 0\n')):
            for headers, expected in (
                    (condition, True), (condition + negate, False),
                    (condition + negate + negate, True),
                    (condition + condition + negate, False),
                    (condition + condition + negate + 'WaitConditionOr: 2\n', True)):
                with self.subTest(table=table, headers=headers):
                    self.assertEqual(expected, fulfilled('GET %s\n%s\n' % (table, headers)))

    def test_many_commands(self):
        command = '[1303425876] SCHEDULE_FORCED_HOST_CHECK;test_host_0;1303425870'
        self.assertEqual('', self.ask(('COMMAND %s\n' % command) * 4))
        self.assertEqual([command] * 4, [self.livestatus_broker.from_q.get(timeout=5).cmd_line
                                         for _ in range(4)])
        self.assertRaises(queue.Empty, self.livestatus_broker.from_q.get, block=False)


class ListeningTest(LivestatusTest):
    """The main thread of the module runs and listens on a free port."""

    def setUp(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.module_params = dict(self.module_params, port=str(self.port))
        super(ListeningTest, self).setUp()
        time_hacker.set_real_time()
        self.thread = threading.Thread(target=self.livestatus_broker.main_thread_run)
        self.addCleanup(self.stop)  # even if it does not listen: Python waits for its threads
        self.thread.start()
        limit = time.time() + 10
        while not self.livestatus_broker.listeners and time.time() < limit:
            time.sleep(0.05)
        self.assertTrue(self.livestatus_broker.listeners)

    def tearDown(self):
        pass  # The thread opened the log database: it closes it too.

    def stop(self):
        self.livestatus_broker.interrupted = True
        self.thread.join(20)
        time_hacker.set_my_time()
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        self.assertFalse(self.thread.is_alive())

    def ask_socket(self, request):
        with socket.create_connection(('127.0.0.1', self.port), 10) as client:
            client.sendall(request.encode())
            client.shutdown(socket.SHUT_WR)
            answer = b''
            while True:
                data = client.recv(4096)
                if not data:
                    return answer.decode()
                answer += data


class TestListening(ListeningTest):

    def test_query(self):
        self.assertLines('test_host_0\ntest_router_0\n',
                         self.ask_socket('GET hosts\nColumns: name\n\n'))

    def test_wait_until_the_timeout(self):
        now = int(time.time()) + 3600
        command = '[%d] SCHEDULE_FORCED_HOST_CHECK;test_host_0;%d' % (now, now)
        start = time.time()
        answer = self.ask_socket('COMMAND %s\n%sResponseHeader: fixed16\n\n' % (
            command, WAIT % {'now': now, 'timeout': 1000}))
        self.assertGreater(time.time() - start, 0.9)
        self.assertEqual('200 %11d\n' % (len(answer) - 16), answer[:16])
        self.assertEqual([[0, 0, '']], json.loads(answer[16:]))
        received = self.livestatus_broker.from_q.get(timeout=5)
        self.assertIsInstance(received, ExternalCommand)
        self.assertEqual(command, received.cmd_line)


class TestAllowedHost(ListeningTest):

    module_params = {'allowed_hosts': '127.0.0.1'}

    def test_query(self):
        self.assertIn('test_host_0', self.ask_socket('GET hosts\nColumns: name\n\n'))


class TestNotAllowedHost(ListeningTest):

    module_params = {'allowed_hosts': '192.0.2.1'}

    def test_query(self):
        try:
            self.assertEqual('', self.ask_socket('GET hosts\nColumns: name\n\n'))
        except OSError as exp:  # closed before the end of the request
            self.assertIn(exp.errno, (errno.ECONNRESET, errno.EPIPE, errno.ENOTCONN))


if __name__ == '__main__':
    unittest.main()
