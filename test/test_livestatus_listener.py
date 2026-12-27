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
import json
import os
import re
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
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
        self.assertTrue(lib.wait_until(lambda: broker._listening_thread), broker.errors)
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


class TestHealthCheck(ListenerTest):
    """bin/shinken-healthcheck, with the options of the module that change the answers."""

    def healthcheck(self, port, *options):
        script = os.path.join(lib.REPO, 'bin', 'shinken-healthcheck')
        return subprocess.run([sys.executable, script, '--port', str(port), *options],
                              capture_output=True, text=True, timeout=30)

    def check_livestatus(self, port):
        """What --daemon broker --livestatus adds to the probe of the daemon."""
        script = runpy.run_path(os.path.join(lib.REPO, 'bin', 'shinken-healthcheck'))
        return script['check_livestatus']('127.0.0.1', port, 5)

    def broker(self, **options):
        port = lib.free_port()
        self.run_broker(self.make_broker(host='127.0.0.1', port=str(port), **options))
        return port

    def test_usual_options(self):
        port = self.broker()
        self.assertIsNone(self.check_livestatus(port))
        done = self.healthcheck(port)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertIn('2 host(s), 1 service(s)', done.stdout)

    def test_require_authuser(self):
        port = self.broker(require_authuser='1')
        # Livestatus works, and refuses us as it was asked to
        self.assertIsNone(self.check_livestatus(port))
        done = self.healthcheck(port)
        self.assertEqual(2, done.returncode)
        self.assertIn('answer 403: Forbidden: the AuthUser header is required', done.stderr)
        self.assertIn('--auth-user', done.stderr)
        done = self.healthcheck(port, '--auth-user', 'test_contact')
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertIn('2 host(s), 1 service(s)', done.stdout)

    def test_other_errors(self):
        port = self.broker(allowed_hosts='192.0.2.7')
        self.assertIn('without an answer', self.check_livestatus(port))
        self.assertIn('without an answer', self.healthcheck(port).stderr)
        with socket.create_server(('127.0.0.1', 0)) as server:
            def answer():
                for text in (b'500          10\ninternal!\n', b'nonsense', b'200          99\n[]'):
                    client, _ = server.accept()
                    with client:
                        lib.read_all(client)
                        client.sendall(text)
            thread = threading.Thread(target=answer, daemon=True)
            thread.start()
            port = server.getsockname()[1]
            self.assertIn('answer 500: internal!', self.check_livestatus(port))
            self.assertIn('nonsense', self.check_livestatus(port))
            self.assertIn('incomplete', self.check_livestatus(port))
            thread.join(10)


class TestTraffic(ListenerTest):
    """Performance Info of Thruk shows them."""

    def test_connections_and_requests(self):
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()))
        self.run_broker(broker)
        request = (b'GET status\nColumns: connections requests connections_rate requests_rate\n'
                   b'OutputFormat: json\nKeepAlive: on\nResponseHeader: fixed16\n\n')
        counters = broker.livestatus.counters
        rows = []
        for clients in (1, 2):
            sock = self.client(broker)
            self.assertTrue(lib.wait_until(lambda: counters.count('connections') == clients))
            for _ in range(2):
                sock.sendall(request)
                size = int(lib.read_exactly(sock, 16)[4:])
                rows += json.loads(lib.read_exactly(sock, size))
        self.assertEqual([[1, 1], [1, 2], [2, 3], [2, 4]], [row[:2] for row in rows])
        counters.last_update -= 100
        counters.calc_rate()
        sock.sendall(request)
        size = int(lib.read_exactly(sock, 16)[4:])
        (row,) = json.loads(lib.read_exactly(sock, size))
        self.assertGreater(row[3], row[2])
        self.assertGreater(row[2], 0)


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

    def test_many_clients_together(self):
        """They all have a place, even when the listening thread is busy."""
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()),
                                  socket=os.path.join(directory, 'live'))
        broker.create_listeners()
        self.addCleanup(broker.do_stop)
        for listener in broker.listeners:
            for _ in range(60):
                client = socket.socket(listener.family, socket.SOCK_STREAM)
                self.sockets.append(client)
                # The system answers alone, or tries again after one second
                client.settimeout(0.9)
                client.connect(listener.getsockname())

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
        with mock.patch.object(broker, '_listening_thread_run', lambda: time.sleep(1)):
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
        for name in ('max_connections', 'max_request_size', 'idle_timeout', 'max_wait_time'):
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


class TestUnixSocket(ListenerTest):

    def setUp(self):
        super().setUp()
        self.previous_umask = os.umask(0o027)

    def tearDown(self):
        os.umask(self.previous_umask)
        super().tearDown()

    def mode_of(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def test_access_rights(self):
        for options, mode in (({}, 0o660), ({'socket_mode': '0600'}, 0o600),
                              ({'socket_mode': '666'}, 0o666)):
            path = os.path.join(self.tmpdir, 'live')
            broker = self.make_broker(socket=path, **options)
            umasks = []
            bind = socket.socket.bind

            class Socket(socket.socket):
                def bind(self, address):
                    bind(self, address)
                    umasks.append(stat.S_IMODE(os.stat(address).st_mode))

            with mock.patch('socket.socket', Socket):
                broker.create_listeners()
            self.assertEqual(mode, self.mode_of(path))
            self.assertEqual([0o600], umasks)  # until the chmod()
            self.assertEqual(0o027, os.umask(0o027))
            broker.do_stop()
            self.assertFalse(os.path.exists(path))

    def test_invalid_mode(self):
        for mode in ('rw', '888', '1777', '', '0660 '):
            with self.assertRaisesRegex(ValueError, 'socket_mode'):
                self.make_broker(socket_mode=mode)

    def test_missing_directories(self):
        path = os.path.join(self.tmpdir, 'a', 'b', 'live')
        broker = self.make_broker(socket=path)
        self.run_broker(broker)
        self.assert_answers(self.client(broker))

    def test_relative_path(self):
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.tmpdir)
        broker = self.make_broker(socket='live')
        broker.create_listeners()
        os.chdir(cwd)
        self.assertTrue(os.path.exists(os.path.join(self.tmpdir, 'live')))
        broker.do_stop()
        self.assertEqual([], os.listdir(self.tmpdir))

    def test_existing_file(self):
        path = os.path.join(self.tmpdir, 'live')
        with open(path, 'w') as handle:
            handle.write('precious')
        broker = self.make_broker(socket=path)
        with self.assertRaisesRegex(OSError, 'not a socket'):
            broker.create_listeners()
        with open(path) as handle:
            self.assertEqual('precious', handle.read())

    def test_socket_of_a_previous_run(self):
        path = os.path.join(self.tmpdir, 'live')
        old = self.make_broker(socket=path)
        old.create_listeners()
        new = self.make_broker(socket=path)
        self.run_broker(new)
        # The end of the old process does not remove the socket of the new one
        old.do_stop()
        self.assert_answers(self.client(new))

    def test_tcp_and_unix(self):
        broker = self.make_broker(host='127.0.0.1', port=str(lib.free_port()),
                                  socket=os.path.join(self.tmpdir, 'live'),
                                  allowed_hosts='192.0.2.1')
        self.run_broker(broker)
        # allowed_hosts is only for TCP
        self.assert_answers(self.client(broker, 1))
        self.assertEqual(b'', lib.read_all(self.client(broker, 0)))


class TestStartWarning(ListenerTest):
    """Commands accepted from every machine of the network, or no limit for the regexes."""

    def warnings(self, **options):
        params = {'host': '0.0.0.0', 'port': str(lib.free_port())}
        params.update(options)
        broker = self.make_broker(**params)
        with self.assertLogs('Shinken', 'INFO') as logs:
            broker.create_listeners()
        broker.do_stop()
        return [record.getMessage() for record in logs.records if record.levelname == 'WARNING']

    def test_without_the_package_regex(self):
        for package, count in ((None, 1), (re, 0)):
            broker = self.make_broker()
            with mock.patch('livestatus.livestatus_query.regex', package), \
                    self.assertLogs('Shinken', 'INFO') as logs:
                broker.init()
            warnings = [line for line in logs.output if line.startswith('WARNING')]
            self.assertEqual(count, len(warnings))
            self.assertIs(package is None, '-m pip install regex' in ''.join(warnings))

    def test_open_to_everybody(self):
        for host in ('0.0.0.0', '*'):
            warning, = self.warnings(host=host)
            self.assertIn('allowed_hosts', warning)
            self.assertIn('0.0.0.0', warning)

    def test_restricted(self):
        for options in ({'host': '127.0.0.1'}, {'host': 'localhost'}, {'host': '127.0.0.2'},
                        {'allow_commands': '0'}, {'allowed_hosts': '192.0.2.1'}):
            self.assertEqual([], self.warnings(**options), options)


class TestShippedAddress(unittest.TestCase):
    """127.0.0.1 in etc/, every interface inside the container only."""

    LINES = '''define module {
    module_name     other
    module_type     named_pipe
    host            127.0.0.1
}
# host 127.0.0.1
define module{
\thost\tlocalhost ; local
\tmodule_type\tlivestatus
\tmodule_name\tsecond
}
define module {
    module_type     livestatus
    host            192.0.2.1
}
'''

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmpdir)
        self.config = os.path.join(self.tmpdir, 'etc')
        shutil.copytree(os.path.join(lib.REPO, 'etc', 'modules'),
                        os.path.join(self.config, 'modules'))
        with open(os.path.join(self.config, 'modules', 'others.cfg'), 'w') as handle:
            handle.write(self.LINES)

    def in_the_container(self, name, **env):
        """A file of the configuration as the daemons of the container read it."""
        runtime = os.path.join(self.tmpdir, 'runtime')
        env.update({'PATH': os.environ['PATH'], 'SHINKEN_CONTAINER_DNS': '1',
                    'SHINKEN_CONFIG': self.config, 'SHINKEN_RUNTIME_CONFIG': runtime})
        return subprocess.run(
            ['sh', os.path.join(lib.REPO, 'containers', 'entrypoint.sh'), 'cat',
             os.path.join(runtime, 'modules', name)],
            env=env, stdout=subprocess.PIPE, check=True, text=True).stdout

    def options(self, text):
        return dict(line.split()[:2] for line in text.splitlines()
                    if line.startswith(' ') and not line.strip().startswith('#'))

    def test_shipped_file(self):
        with open(os.path.join(self.config, 'modules', 'livestatus.cfg')) as handle:
            shipped = handle.read()
        self.assertEqual('127.0.0.1', self.options(shipped)['host'])
        self.assertEqual('1', self.options(shipped)['allow_commands'])
        adapted = self.in_the_container('livestatus.cfg')
        self.assertEqual('0.0.0.0', self.options(adapted)['host'])
        # Nothing else changes
        self.assertEqual(shipped, re.sub(r'(\n    host +)0\.0\.0\.0\n', r'\g<1>127.0.0.1\n', adapted))

    def test_other_modules(self):
        self.assertEqual(self.LINES.replace('localhost', '0.0.0.0'),
                         self.in_the_container('others.cfg'))

    def test_status_webui(self):
        """The page has no authentication: same rule as Livestatus."""
        with open(os.path.join(self.config, 'modules', 'status-webui.cfg')) as handle:
            self.assertEqual('127.0.0.1', self.options(handle.read())['host'])
        for env, address in (({}, '0.0.0.0'), ({'SHINKEN_STATUS_WEBUI_HOST': '127.0.0.1'}, '127.0.0.1'),
                             ({'SHINKEN_LIVESTATUS_HOST': '127.0.0.1'}, '0.0.0.0')):
            adapted = self.in_the_container('status-webui.cfg', **env)
            self.assertEqual(address, self.options(adapted)['host'], env)
        # And when the entrypoint creates the file
        os.unlink(os.path.join(self.config, 'modules', 'status-webui.cfg'))
        created = self.in_the_container('status-webui.cfg', SHINKEN_STATUS_WEBUI='1')
        self.assertEqual({'module_type': 'status_webui', 'host': '0.0.0.0', 'port': '8080',
                          'module_name': 'status-webui'}, self.options(created))

    def test_chosen_address(self):
        env = {'SHINKEN_LIVESTATUS_HOST': '127.0.0.1'}
        self.assertEqual('127.0.0.1',
                         self.options(self.in_the_container('livestatus.cfg', **env))['host'])


class TestStop(ListenerTest):

    def test_stop_twice(self):
        """main_thread_run() calls do_stop(), and then BaseModule._main()."""
        store = mock.Mock(**{'open.return_value': None})
        broker = self.make_broker(store=store, host='127.0.0.1', port=str(lib.free_port()))
        thread = self.run_broker(broker)
        client = self.client(broker)
        self.assert_answers(client)
        store.close.reset_mock()
        # The thread may answer before the listening thread has noted it
        self.assertTrue(lib.wait_until(lambda: broker.client_connections))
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
