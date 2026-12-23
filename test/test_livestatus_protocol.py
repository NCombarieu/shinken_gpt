#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The Livestatus protocol seen from a socket: requests, answers, timeouts."""

import socket
import time
import unittest

import livestatus_testlib as lib


class TestRequestReading(lib.LivestatusTest):
    """Where a request ends."""

    def test_end_of_input_ends_a_query(self):
        """echo ... | nc, unixcat: no empty line before the half-close."""
        broker = self.make_broker()
        for request in ('GET services\nColumns: description state\n',
                        'GET services\nColumns: description state',
                        'GET services\r\nColumns: description state\r\n'):
            self.assertEqual('test_ok_0;0\n', self.ask(broker, request), repr(request))

    def test_end_of_input_ends_a_command(self):
        broker = self.make_broker()
        self.assertEqual('', self.ask(broker, 'COMMAND [1] DISABLE_NOTIFICATIONS\n'))
        self.assertEqual(['[1] DISABLE_NOTIFICATIONS'],
                         [command.cmd_line for command in lib.drain(broker.from_q)])

    def test_cut_command_is_dropped(self):
        broker = self.make_broker()
        with self.assertLogs('Shinken', 'WARNING') as logs:
            self.assertEqual('', self.ask(broker, 'COMMAND [1] DISABLE_HOST_CHECK;srv-1\n'
                                                  'COMMAND [1] DISABLE_HOST_CHECK;srv-1'))
        self.assertEqual(1, len(lib.drain(broker.from_q)))
        self.assertIn('192.0.2.7:41234', logs.output[0])

    def test_lf_and_crlf_requests_in_one_packet(self):
        broker = self.make_broker()
        first = 'GET contacts\r\nColumns: name\r\nKeepAlive: on\r\n\r\n'
        second = 'GET services\nColumns: description\nKeepAlive: on\n\n'
        self.assertEqual('test_contact\ntest_ok_0\n', self.ask(broker, first + second))
        self.assertEqual('test_ok_0\ntest_contact\n', self.ask(broker, second + first))

    def test_request_cut_anywhere(self):
        broker = self.make_broker()
        for end in ('\n\n', '\r\n\r\n'):
            request = ('\r\nGET hosts\nColumns: name\nKeepAlive: on' + end).encode()
            thread, sock = self.connect(broker, start=False)
            thread.buffer += request
            self.assertEqual(request, thread.get_request())
            for position in range(len(request)):
                thread.buffer += request[:position]
                self.assertIsNone(thread.get_request())
                thread.buffer += request[position:]
                self.assertEqual(request, thread.get_request())
                self.assertIsNone(thread.get_request())
                self.assertEqual(b'', bytes(thread.buffer))

    def test_too_large_request_is_refused(self):
        broker = self.make_broker()
        self.assertEqual(1024 * 1024, broker.max_request_size)
        thread, sock = self.connect(broker)
        sock.settimeout(10)
        with self.assertLogs('Shinken', 'ERROR') as logs:
            with self.assertRaises(OSError):
                for _ in range(200):
                    sock.sendall(b'Filter: name = test_host_0\n' * 1000)
            thread.join(10)
        self.assertIn('1048576', ''.join(logs.output))
        # The limit is for one request, not for the connection.
        broker = self.make_broker(max_request_size='60')
        request = 'GET contacts\nColumns: name\nKeepAlive: on\n\n'
        self.assertEqual('test_contact\n' * 10, self.ask(broker, request * 10))


if __name__ == '__main__':
    unittest.main()
