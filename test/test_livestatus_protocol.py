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

import ast
import fcntl
import json
import resource
import socket
import time
import unittest
from unittest import mock

import livestatus_testlib as lib

from livestatus.livestatus_client_thread import LiveStatusClientThread
from livestatus.mapping import table_class_map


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


class TestAnswers(lib.LivestatusTest):
    """Length and format of the answers."""

    TEXT = '\u00c9t\u00e9 \u20ac'  # 5 characters, 9 bytes

    def make_accented_broker(self):
        now = int(time.time())
        host = self.sched.hosts.find_by_name('test_host_0')
        service = self.sched.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')
        host.alias = service.display_name = host.output = service.output = self.TEXT
        for command in ('ADD_HOST_COMMENT;test_host_0;1;me;' + self.TEXT,
                        'ADD_SVC_COMMENT;test_host_0;test_ok_0;1;me;' + self.TEXT,
                        'SCHEDULE_HOST_DOWNTIME;test_host_0;%d;%d;1;0;600;me;%s'
                        % (now, now + 600, self.TEXT)):
            self.sched.run_external_command('[%d] %s' % (now, command))
        store = lib.sqlite_store(self.tmpdir)
        broker = self.make_broker(store=store)
        store.load(broker)
        store.open()
        store.prepare_log_db_table()
        store.manage_log_brok(lib.log_brok('[%d] HOST ALERT: test_host_0;DOWN;HARD;1;%s'
                                           % (now, self.TEXT)))
        store.commit()
        return broker

    def test_fixed16_length_is_in_bytes(self):
        broker = self.make_accented_broker()
        # The table status counts the requests, and staleness is an age: the two answers would differ
        broker.livestatus.counters.increment = lambda counter: None
        clock = mock.patch('livestatus.mapping.time', mock.Mock(time=lambda: 1000000000))
        clock.start()
        self.addCleanup(clock.stop)
        accented = set()
        for table in sorted(table for table in table_class_map if table):
            for outputformat in ('csv', 'json', 'python'):
                request = ('GET %s\nOutputFormat: %s\nResponseHeader: fixed16\nKeepAlive: on\n\n'
                           % (table, outputformat)).encode()
                _, sock = self.connect(broker)
                sock.sendall(request * 2 + b'GET contacts\nColumns: name\n\n')
                first = lib.read_fixed16(sock)
                self.assertEqual(first, lib.read_fixed16(sock), (table, outputformat))
                if self.TEXT in first[1].decode('utf-8'):
                    accented.add((table, outputformat))
                # Nothing left between the answers
                sock.shutdown(socket.SHUT_WR)
                self.assertEqual(b'test_contact\n', lib.read_all(sock), (table, outputformat))
        for table in ('hosts', 'services', 'comments', 'downtimes', 'log', 'hostsbygroup'):
            self.assertIn((table, 'csv'), accented)
            self.assertIn((table, 'python'), accented)

    def test_fixed16_length_of_an_error(self):
        broker = self.make_broker()
        _, sock = self.connect(broker)
        sock.sendall('GET h\u00f4tes\nResponseHeader: fixed16\n\n'.encode('utf-8'))
        sock.shutdown(socket.SHUT_WR)
        code, body = lib.read_fixed16(sock)
        self.assertEqual(404, code)
        self.assertIn("'h\u00f4tes'", body.decode('utf-8'))
        self.assertEqual(b'', lib.read_all(sock))

    def test_json_and_python_rows(self):
        """Both formats give the same rows; none shows a bytes literal, a
        generator or a flat header."""
        broker = self.make_accented_broker()
        cases = (
            ('GET hosts\nColumns: name alias state\nFilter: name = test_host_0\n',
             [['test_host_0', self.TEXT, 0]]),
            ('GET hosts\nColumns: name alias\nFilter: name = test_host_0\nColumnHeaders: on\n',
             [['name', 'alias'], ['test_host_0', self.TEXT]]),
            ('GET hosts\nColumns: name\nFilter: name = unknown\n', []),
            ('GET hosts\nStats: state = 0\nStats: state = 1\n', [[2, 0]]),
            ('GET hosts\nStats: sum latency as lat\nColumnHeaders: on\n', [['lat'], [0.0]]),
            ('GET hosts\nColumns: alias\nFilter: name = test_host_0\n'
             'Stats: sum latency as lat\nStats: max latency as top\nColumnHeaders: on\n',
             [['alias', 'lat', 'top'], [self.TEXT, 0.0, 0.0]]),
        )
        for request, expected in cases:
            for outputformat, load in (('json', json.loads), ('python', ast.literal_eval)):
                answer = self.ask(broker, request + 'OutputFormat: %s\n\n' % outputformat)
                self.assertEqual(expected, load(answer), (request, outputformat))

    def test_csv_stats_with_headers(self):
        broker = self.make_accented_broker()
        self.assertEqual('alias;lat\n%s;0.0\n' % self.TEXT, self.ask(
            broker, 'GET hosts\nColumns: alias\nFilter: name = test_host_0\n'
                    'Stats: sum latency as lat\nColumnHeaders: on\n\n'))


class TestKeepAlive(lib.LivestatusTest):
    """When the server closes the connection."""

    QUERY = b'GET contacts\nColumns: name\nResponseHeader: fixed16\n'
    ANSWER = (200, b'test_contact\n')

    def test_closed_after_the_answer_by_default(self):
        broker = self.make_broker()
        for header in (b'', b'KeepAlive: off\n'):
            thread, sock = self.connect(broker)
            sock.sendall(self.QUERY + header + b'\n')  # no half-close
            self.assertEqual(self.ANSWER, lib.read_fixed16(sock))
            self.assertEqual(b'', lib.read_all(sock, timeout=2))
            thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_kept_open_on_request(self):
        broker = self.make_broker()
        for header in (b'KeepAlive: on\n', b'KeepAlive:on\r\n'):
            _, sock = self.connect(broker)
            for _ in range(3):
                sock.sendall(self.QUERY + header + b'\n')
                self.assertEqual(self.ANSWER, lib.read_fixed16(sock))
            # The last query says that it is the last one
            sock.sendall(self.QUERY + b'\n')
            self.assertEqual(self.ANSWER, lib.read_fixed16(sock))
            self.assertEqual(b'', lib.read_all(sock, timeout=2))

    def test_kept_open_after_an_error(self):
        _, sock = self.connect(self.make_broker())
        sock.sendall(b'GET nothing\nResponseHeader: fixed16\nKeepAlive: on\n\n')
        self.assertEqual(404, lib.read_fixed16(sock)[0])
        sock.sendall(self.QUERY + b'\n')
        self.assertEqual(self.ANSWER, lib.read_fixed16(sock))

    def test_requests_sent_together(self):
        _, sock = self.connect(self.make_broker())
        sock.sendall((self.QUERY + b'\n') * 3)
        for _ in range(3):
            self.assertEqual(self.ANSWER, lib.read_fixed16(sock))
        self.assertEqual(b'', lib.read_all(sock, timeout=2))

    def test_command_then_query(self):
        broker = self.make_broker()
        thread, sock = self.connect(broker)
        sock.sendall(b'COMMAND [1] DISABLE_NOTIFICATIONS\n\n')
        self.assertIn('DISABLE_NOTIFICATIONS', broker.from_q.get(timeout=5).cmd_line)
        sock.sendall(self.QUERY + b'\n')
        self.assertEqual(self.ANSWER, lib.read_fixed16(sock))
        self.assertEqual(b'', lib.read_all(sock, timeout=2))

    def test_connection_after_a_command_is_not_kept_for_long(self):
        thread, sock = self.connect(self.make_broker(), start=False)
        thread.read_timeout = 1
        thread.start()
        sock.sendall(b'COMMAND [1] DISABLE_NOTIFICATIONS\n\n')
        self.assertEqual(b'', lib.read_all(sock, timeout=5))


class TestTimeouts(lib.LivestatusTest):
    """A silent client does not keep its thread and its socket for ever."""

    def start_client(self, broker, **timeouts):
        thread, sock = self.connect(broker, start=False)
        for name, value in timeouts.items():
            setattr(thread, name, value)
        thread.start()
        return thread, sock

    def test_half_sent_request(self):
        thread, sock = self.start_client(self.make_broker(), read_timeout=2)
        with self.assertLogs('Shinken', 'ERROR') as logs:
            sock.sendall(b'GET hosts\nCol')
            self.assertEqual(b'', lib.read_all(sock, timeout=5))
            thread.join(5)
        self.assertIn('Timeout', logs.output[0])

    def test_slow_request(self):
        """The timeout starts again at each byte received."""
        _, sock = self.start_client(self.make_broker(), read_timeout=1)
        for part in (b'GET contacts\n', b'Columns: ', b'name\n', b'\n'):
            sock.sendall(part)
            time.sleep(0.7)
        sock.shutdown(socket.SHUT_WR)
        self.assertEqual(b'test_contact\n', lib.read_all(sock))

    def test_idle_connection(self):
        self.assertEqual(300, self.make_broker().idle_timeout)
        _, sock = self.connect(self.make_broker(idle_timeout='1'))
        self.assertEqual(b'', lib.read_all(sock, timeout=5))

    def test_keepalive_longer_than_the_read_timeout(self):
        _, sock = self.start_client(self.make_broker(), read_timeout=1)
        request = b'GET contacts\nColumns: name\nResponseHeader: fixed16\nKeepAlive: on\n\n'
        for _ in range(2):
            sock.sendall(request)
            self.assertEqual((200, b'test_contact\n'), lib.read_fixed16(sock))
            time.sleep(2.5)

    def test_reader_which_does_not_read(self):
        self.sched.hosts.find_by_name('test_host_0').alias = 'x' * 4000000
        thread, sock = self.start_client(self.make_broker(), write_timeout=1)
        with self.assertLogs('Shinken', 'ERROR') as logs:
            sock.sendall(b'GET hosts\nColumns: alias\n\n')
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertIn('write timeout', logs.output[0])

    def test_slow_reader_gets_everything(self):
        self.sched.hosts.find_by_name('test_host_0').alias = 'x' * 4000000
        _, sock = self.start_client(self.make_broker(), write_timeout=1)
        sock.sendall(b'GET hosts\nColumns: alias\nFilter: name = test_host_0\n'
                     b'ResponseHeader: fixed16\n\n')
        time.sleep(0.5)
        code, body = lib.read_fixed16(sock)
        self.assertEqual((200, 4000001), (code, len(body)))

    def test_descriptor_above_the_select_limit(self):
        broker = self.make_broker()
        _, limit = resource.getrlimit(resource.RLIMIT_NOFILE)
        if limit != resource.RLIM_INFINITY and limit < 1100:
            self.skipTest('needs 1100 file descriptors')
        soft = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
        if soft != resource.RLIM_INFINITY and soft < 1100:
            resource.setrlimit(resource.RLIMIT_NOFILE, (1100, limit))
            self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, limit))
        server_side, client_side = socket.socketpair()
        high = fcntl.fcntl(server_side.fileno(), fcntl.F_DUPFD_CLOEXEC, 1050)
        server_side.close()
        thread = LiveStatusClientThread(socket.socket(fileno=high), '', broker)
        self.clients.append((thread, client_side))
        thread.start()
        client_side.sendall(b'GET contacts\nColumns: name\n\n')
        client_side.shutdown(socket.SHUT_WR)
        self.assertEqual(b'test_contact\n', lib.read_all(client_side))


class TestWait(lib.LivestatusTest):
    """WaitCondition headers: the answer comes when something happens."""

    HOST = ('GET hosts\nColumns: name state\nFilter: name = test_host_0\n'
            'WaitObject: test_host_0\nWaitCondition: state = 1\nWaitTrigger: check\n')

    def go_down(self, broker):
        broker.rg.hosts.find_by_name('test_host_0').state = 'DOWN'
        broker.rg.hosts.find_by_name('test_host_0').state_id = 1

    def test_fulfilled(self):
        broker = self.make_broker()
        _, sock = self.connect(broker)
        sock.sendall((self.HOST + 'WaitTimeout: 20000\nKeepAlive: on\n\n').encode())
        with self.assertRaises(TimeoutError):
            lib.read_exactly(sock, 1, timeout=0.5)
        self.go_down(broker)
        answer = b'test_host_0;1\n'
        self.assertEqual(answer, lib.read_exactly(sock, len(answer), timeout=5))
        sock.sendall((self.HOST + 'WaitTimeout: 20000\n\n').encode())
        self.assertEqual(answer, lib.read_all(sock, timeout=5))

    def test_timeout(self):
        start = time.monotonic()
        # Half-closed: the client still waits for the answer
        self.assertEqual('test_host_0;0\n',
                         self.ask(self.make_broker(), self.HOST + 'WaitTimeout: 1500\n\n'))
        self.assertTrue(1.4 < time.monotonic() - start < 4)

    def test_default_timeout(self):
        self.assertEqual(3600, self.make_broker().max_wait_time)
        _, sock = self.connect(self.make_broker(max_wait_time='1'))
        sock.sendall((self.HOST + '\n').encode())
        self.assertEqual(b'test_host_0;0\n', lib.read_all(sock, timeout=5))

    def test_abandoned(self):
        broker = self.make_broker()
        for headers, half_close in (('', False), ('', True), ('WaitTimeout: 60000\n', False)):
            thread, sock = self.connect(broker)
            sock.sendall((self.HOST + headers + '\n').encode())
            self.assertTrue(lib.wait_until(lambda: thread.requests_received == 1))
            if half_close:
                sock.shutdown(socket.SHUT_WR)
            else:
                sock.close()
            thread.join(3)
            self.assertFalse(thread.is_alive(), (headers, half_close))

    def test_error_in_the_condition(self):
        request = self.HOST.replace('WaitCondition: state', 'WaitCondition: unknown')
        self.assertRegex(self.ask(self.make_broker(), request
                                  + 'WaitTimeout: 60000\nResponseHeader: fixed16\n\n', 5), '^4')

    def make_log_broker(self):
        store = lib.sqlite_store(self.tmpdir, use_aggressive_sql='1')
        broker = self.make_broker(store=store)
        store.load(broker)
        store.open()
        store.prepare_log_db_table()
        return broker, store

    def test_log_line(self):
        broker, store = self.make_log_broker()
        now = int(time.time())

        def log(line):
            store.manage_log_brok(lib.log_brok('[%d] %s' % (now, line)))
            store.commit()

        log('HOST ALERT: test_host_0;UP;HARD;1;before')
        thread, sock = self.connect(broker)
        # The filter of the query does not select the line of the condition
        sock.sendall(('GET log\nColumns: plugin_output\nFilter: time >= %d\nFilter: state = 0\n'
                      'WaitCondition: type = HOST ALERT\nWaitCondition: state = 1\n'
                      'WaitConditionAnd: 2\nWaitTimeout: 20000\nWaitTrigger: log\n\n'
                      % (now - 60)).encode())
        with self.assertRaises(TimeoutError):
            lib.read_exactly(sock, 1, timeout=1.5)
        log('SERVICE ALERT: test_host_0;test_ok_0;WARNING;HARD;1;other type')
        with self.assertRaises(TimeoutError):
            lib.read_exactly(sock, 1, timeout=1.5)
        log('HOST ALERT: test_host_0;DOWN;HARD;1;after')
        self.assertEqual(b'before\n', lib.read_all(sock, timeout=5))


if __name__ == '__main__':
    unittest.main()
