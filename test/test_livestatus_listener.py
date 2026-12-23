#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The listening side of the Livestatus module: sockets, access, limits, stop."""

import errno
import socket
import threading
import time
import unittest
from unittest import mock

import livestatus_testlib as lib

QUERY = b'GET contacts\nColumns: name\nKeepAlive: on\n\n'
ANSWER = b'test_contact\n'


class ListenerTest(lib.LivestatusTest):
    """Run the main loop of the module in a thread of the test."""

    def setUp(self):
        super().setUp()
        self.brokers = []
        self.sockets = []

    def tearDown(self):
        for sock in self.sockets:
            sock.close()
        for broker, thread in self.brokers:
            broker.interrupted = True
            thread.join(15)
            self.assertFalse(thread.is_alive())
        super().tearDown()

    def run_broker(self, broker):
        """Start the module like do_main() does; return its thread."""
        broker.modules_manager = mock.Mock(**{'get_internal_instances.return_value': []})
        broker.errors = []

        def main():
            try:
                broker.main_thread_run()
            except Exception as err:
                broker.errors.append(err)

        thread = threading.Thread(target=main, daemon=True)
        self.brokers.append((broker, thread))
        thread.start()
        self.assertTrue(lib.wait_until(broker._listening_thread.is_alive), broker.errors)
        return thread

    def client(self, broker, index=0):
        """A client connected to one of the listeners."""
        address = broker.listeners[index].getsockname()
        sock = socket.socket(broker.listeners[index].family, socket.SOCK_STREAM)
        self.sockets.append(sock)
        sock.settimeout(10)
        sock.connect(address)
        return sock

    def assert_answers(self, sock):
        sock.sendall(QUERY)
        self.assertEqual(ANSWER, lib.read_exactly(sock, len(ANSWER)))


class TestListeningThread(ListenerTest):
    """The listening thread survives, and its death is noticed."""

    def test_accept_error(self):
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()))
        errors = [OSError(errno.EMFILE, 'Too many open files'),
                  OSError(errno.ENFILE, 'Too many open files in system'),
                  ConnectionAbortedError(errno.ECONNABORTED, 'aborted'),
                  BlockingIOError(errno.EAGAIN, 'nobody'),
                  ValueError('unexpected')]

        class Listener(socket.socket):
            def accept(self):
                if errors:
                    raise errors.pop(0)
                return super().accept()

        broker.create_listeners()
        broker.listeners[0] = Listener(fileno=broker.listeners[0].detach())
        with mock.patch.object(broker, 'create_listeners'), \
                self.assertLogs('Shinken', 'ERROR') as logs:
            self.run_broker(broker)
            self.assert_answers(self.client(broker))
        self.assertEqual([], errors)
        # One line for the two first errors, one for the unexpected one
        self.assertEqual(2, len(logs.output), logs.output)
        self.assertIn('Too many open files', logs.output[0])

    def test_thread_start_error(self):
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()))
        self.run_broker(broker)
        start = threading.Thread.start
        with mock.patch.object(threading.Thread, 'start', autospec=True,
                               side_effect=RuntimeError("can't start new thread")), \
                self.assertLogs('Shinken', 'ERROR'):
            self.assertEqual(b'', lib.read_all(self.client(broker)))
        self.assertIs(start, threading.Thread.start)
        self.assertEqual({}, broker.client_connections)
        self.assert_answers(self.client(broker))

    def test_max_connections(self):
        self.assertEqual(200, self.make_broker().max_connections)
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()),
                                  max_connections='2')
        self.run_broker(broker)
        first, second = self.client(broker), self.client(broker)
        self.assert_answers(first)
        self.assert_answers(second)
        with self.assertLogs('Shinken', 'ERROR') as logs:
            for _ in range(5):
                self.assertEqual(b'', lib.read_all(self.client(broker)))
        self.assertEqual(1, len(logs.output))
        self.assertIn('max_connections', logs.output[0])
        self.assert_answers(first)
        # A client leaves: there is room for another one
        first.close()
        self.assertTrue(lib.wait_until(lambda: len(broker.client_connections) < 2))
        self.assert_answers(self.client(broker))

    def test_death_of_the_listening_thread(self):
        """The main loop ends, with every other thread: the process of the
        module stops and the broker starts it again."""
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()))
        with mock.patch.object(broker, '_listening_thread', threading.Thread(target=time.sleep,
                                                                             args=(1,))):
            thread = self.run_broker(broker)
            thread.join(10)
            self.assertFalse(thread.is_alive())
        self.assertIn('listening thread', str(broker.errors[0]))

    def test_error_in_the_main_loop(self):
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()))
        thread = self.run_broker(broker)
        client = self.client(broker)
        self.assert_answers(client)
        broker.to_q.put([None])  # not a brok
        thread.join(15)
        self.assertEqual(1, len(broker.errors))
        self.assertFalse(broker._listening_thread.is_alive())
        self.assertEqual(b'', lib.read_all(client))

    def test_log_store_error_closes_the_connection(self):
        store = lib.sqlite_store(self.tmpdir)
        broker = self.make_broker(store=store)
        store.load(broker)
        with mock.patch.object(type(store), 'open', side_effect=OSError('no space')), \
                self.assertLogs('Shinken', 'ERROR') as logs:
            thread, sock = self.connect(broker)
            self.assertEqual(b'', lib.read_all(sock, timeout=5))
            thread.join(5)
        self.assertIn('no space', logs.output[0])

    def test_invalid_limits(self):
        for name in ('max_connections', 'max_request_size', 'idle_timeout'):
            for value in ('many', '-1', '0', ''):
                with self.assertRaisesRegex(ValueError, name):
                    self.make_broker(**{name: value})


class TestAllowedHosts(ListenerTest):

    def test_valid_values(self):
        cases = (
            ('', '192.0.2.1 2001:db8::1', ''),
            ('192.0.2.1, ', '192.0.2.1 ::ffff:192.0.2.1', '192.0.2.10 ::1'),
            ('198.51.100.7,192.0.2.0/24', '198.51.100.7 192.0.2.99', '198.51.100.8 192.0.3.1'),
            ('10.1.2.3/8', '10.200.0.1', '11.0.0.1'),
            ('::1,2001:db8::/32', '::1 2001:db8:1::5', '2001:db9::1 0.0.0.1'),
        )
        for value, accepted, refused in cases:
            broker = self.make_broker(allowed_hosts=value)
            for address in accepted.split():
                self.assertTrue(broker._is_allowed(address), (value, address))
            for address in refused.split():
                self.assertFalse(broker._is_allowed(address), (value, address))

    def test_invalid_value(self):
        """The module does not start, and the error names the wrong item."""
        for value in ('localhost', '192.0.2.1, 192.0.2.256', '192.0.2.0/33', '192.0.2.*'):
            with self.assertRaisesRegex(ValueError, 'allowed_hosts') as caught:
                self.make_broker(allowed_hosts=value)
            self.assertIn(repr(value.split(', ')[-1]), str(caught.exception))

    def test_connections(self):
        for value, accepted in (('192.0.2.1', False), ('127.0.0.0/8, 192.0.2.1', True)):
            broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()),
                                      allowed_hosts=value)
            self.run_broker(broker)
            if accepted:
                self.assert_answers(self.client(broker))
            else:
                with self.assertLogs('Shinken', 'WARNING') as logs:
                    self.assertEqual(b'', lib.read_all(self.client(broker)))
                self.assertIn('127.0.0.1', logs.output[0])

    def test_ipv6_listener(self):
        try:
            with socket.socket(socket.AF_INET6) as sock:
                sock.bind(('::1', 0))
        except OSError:
            self.skipTest('no IPv6 here')
        broker = self.make_broker(host='::1', port=str(lib.free_port()), allowed_hosts='::1')
        self.run_broker(broker)
        self.assert_answers(self.client(broker))


class TestStop(ListenerTest):

    def test_stop_twice(self):
        """main_thread_run() calls do_stop(), and then BaseModule._main()."""
        store = mock.Mock(**{'open.return_value': None})
        broker = self.make_broker(store=store, host='127.0.0.1', port=str(lib.free_port()))
        thread = self.run_broker(broker)
        client = self.client(broker)
        self.assert_answers(client)
        store.close.reset_mock()
        server_thread, = broker.client_connections.values()
        with self.assertNoLogs('Shinken', 'WARNING'):
            broker.interrupted = True
            thread.join(15)
            broker.do_stop()
        self.assertEqual([], broker.errors)
        self.assertFalse(server_thread.is_alive())
        self.assertEqual(b'', lib.read_all(client))
        # The module closes its log store once, the client thread its own copy
        self.assertEqual(2, store.close.call_count)
        self.assertEqual([], broker.listeners)

    def test_stop_before_the_start(self):
        broker = self.make_broker()
        broker.do_stop()
        self.assertTrue(broker.interrupted)

    def test_no_client_accepted_during_the_stop(self):
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()))
        thread = self.run_broker(broker)
        clients = [self.client(broker) for _ in range(20)]
        broker.interrupted = True
        thread.join(15)
        self.assertEqual({}, broker.client_connections)
        for client in clients:
            try:
                self.assertEqual(b'', lib.read_all(client))
            except ConnectionResetError:
                pass  # never accepted: closed with the listening socket


if __name__ == '__main__':
    unittest.main()
