#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The status-webui page: what it publishes, to whom, and its /healthz endpoint."""

import json
import os
import socket
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES_DIR = os.path.join(REPO, 'modules')
if REPO not in sys.path:
    sys.path.insert(0, REPO)
if MODULES_DIR not in sys.path:
    sys.path.append(MODULES_DIR)

from conf_from_text import ConfFromText  # noqa: E402
from shinken.brok import Brok  # noqa: E402
from shinken.comment import Comment  # noqa: E402
from shinken.modulesmanager import ModulesManager  # noqa: E402
from shinken.objects import Host, Service  # noqa: E402
from shinken.objects.module import Module  # noqa: E402

import status_webui.module as webui_mod  # noqa: E402


def free_port():
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class WebUITest(unittest.TestCase):

    def setUp(self):
        self.port = free_port()
        conf = Module({'module_name': 'status-webui', 'module_type': 'status_webui',
                       'host': '127.0.0.1', 'port': str(self.port),
                       'health_max_brok_age': '60'})
        conf.properties = webui_mod.properties.copy()
        self.module = webui_mod.get_instance(conf)
        self.module.init()

    def tearDown(self):
        self.module.quit()

    def get(self, path='/healthz'):
        url = 'http://127.0.0.1:%d%s' % (self.port, path)
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode()

    def brok(self, brok_type, data=None):
        brok = Brok(brok_type, data or {})
        brok.prepare()
        self.module.manage_brok(brok)

    def status(self):
        return json.loads(self.get('/api/status')[1])


class TestHealthz(WebUITest):

    def test_unhealthy_before_configuration(self):
        status, body = self.get()
        self.assertEqual(503, status)
        self.assertIn('no configuration', body)
        # broks unrelated to a configuration are not enough
        self.brok('log', {'log': '[0] INFO: hello'})
        self.assertEqual(503, self.get()[0])

    def test_healthy_with_configuration_and_recent_broks(self):
        self.brok('program_status', {'instance_id': 0})
        self.brok('initial_broks_done', {'instance_id': 0})
        self.assertEqual((200, 'ok\n'), self.get())

    def test_unhealthy_when_broks_stop(self):
        self.brok('initial_broks_done', {'instance_id': 0})
        healthy, reason = self.module.health(now=time.time() + 61)
        self.assertFalse(healthy)
        self.assertIn('no brok received', reason)
        self.assertTrue(self.module.health()[0])

    def test_unhealthy_when_only_the_arbiter_talks(self):
        self.brok('program_status', {'instance_id': 0})
        self.module._last_brok_at -= 61
        self.brok('log', {'log': '[0] INFO: hello'})
        self.assertEqual(503, self.get()[0])
        self.brok('update_program_status', {'instance_id': 0})
        self.assertEqual(200, self.get()[0])

    def test_unhealthy_when_server_thread_died(self):
        self.brok('initial_broks_done', {'instance_id': 0})

        class DeadThread(object):
            def is_alive(self):
                return False

        self.module._server_thread = DeadThread()
        self.assertEqual(503, self.get()[0])


SECRET = 's3cr3t'

CONFIG = """
define command {
    command_name    check_secret
    command_line    /bin/true --password $_HOSTPASSWORD$ --token s3cr3t
}
define contact {
    contact_name    s3cr3t-contact
    email           s3cr3t@example.com
    notificationways nw
}
define host {
    use             gen-host
    host_name       srv-1
    alias           Web server
    address         192.0.2.1
    notes_url       https://wiki.example.com/srv-1
    contacts        s3cr3t-contact
    check_command   check_secret!s3cr3t
    event_handler   check_secret!s3cr3t
    _PASSWORD       s3cr3t
}
define service {
    use             gen-service
    host_name       srv-1
    service_description     Load
    check_command   check_secret!s3cr3t
    contacts        s3cr3t-contact
    _SNMPCOMMUNITY  s3cr3t
}
"""


class TestPublicFields(WebUITest, ConfFromText):
    """No authentication: no password, no command and no contact in the page."""

    def setUp(self):
        super().setUp()
        self.load(CONFIG)
        self.assert_correct()

    def feed(self):
        """All that a scheduler sends to the broker for this configuration."""
        host = self.conf.hosts.find_by_name('srv-1')
        service = self.conf.services.find_srv_by_name_and_hostname('srv-1', 'Load')
        comment = Comment(host, True, 's3cr3t-author', 's3cr3t', 1, 1, 0, False, 0)
        host.add_comment(comment)
        objects = [host, service, self.conf.contacts.find_by_name('s3cr3t-contact'),
                   self.conf.commands.find_by_name('check_secret')]
        broks = [o.get_initial_status_brok() for o in objects]
        host.output, host.state = 'PING OK', 'UP'
        service.output, service.state = 'load <high>', 'CRITICAL'
        for o in (host, service):
            broks += [o.get_update_status_brok(), o.get_check_result_brok(),
                      o.get_next_schedule_brok()]
        broks += [Brok('log', {'log': '[1] EXTERNAL COMMAND: ADD_HOST_COMMENT;srv-1;1;x;s3cr3t'}),
                  Brok('notification_raise', {'contact_name': 's3cr3t-contact'})]
        for brok in broks:
            brok.prepare()
            self.module.manage_brok(brok)

    def test_nothing_secret(self):
        self.feed()
        for path in ('/api/status', '/'):
            status, body = self.get(path)
            self.assertEqual(200, status)
            self.assertIn('srv-1', body)
            self.assertNotIn(SECRET, body.lower())
            self.assertNotIn('check_secret', body)

    def test_useful_fields(self):
        self.feed()
        status = self.status()
        self.assertEqual({'srv-1'}, set(status['hosts']))
        self.assertEqual({'srv-1/Load'}, set(status['services']))
        host = status['hosts']['srv-1']
        for field, value in {'host_name': 'srv-1', 'alias': 'Web server', 'state': 'UP',
                             'address': '192.0.2.1', 'output': 'PING OK', 'state_type': 'HARD',
                             'notes_url': 'https://wiki.example.com/srv-1',
                             'problem_has_been_acknowledged': False,
                             'scheduled_downtime_depth': 0, 'max_check_attempts': 2}.items():
            self.assertEqual(value, host[field], field)
        service = status['services']['srv-1/Load']
        self.assertEqual(('Load', 'CRITICAL', 'load <high>'),
                         (service['service_description'], service['state'], service['output']))
        self.assertIn('<td>load &lt;high&gt;</td>', self.get('/')[1])

    def test_every_public_field_exists(self):
        """A field renamed in the core would silently leave the page."""
        for cls in (Host, Service):
            props = dict(cls.properties, **cls.running_properties)
            for field in webui_mod.PUBLIC_FIELDS[cls.my_type]:
                self.assertIn('full_status', props[field].fill_brok, field)

    def test_events(self):
        self.feed()
        events = self.status()['recent_events']
        self.assertEqual(['update_host_status', 'host_check_result',
                          'update_service_status', 'service_check_result'],
                         [event['type'] for event in events])
        self.assertEqual({'host_name': 'srv-1', 'service_description': 'Load',
                          'state': 'CRITICAL', 'state_type': 'HARD', 'output': 'load <high>'},
                         events[-1]['data'])
        self.assertAlmostEqual(time.time(), events[-1]['timestamp'], delta=60)

    def test_next_check(self):
        self.feed()
        self.brok('service_next_schedule', {'host_name': 'srv-1', 'service_description': 'Load',
                                            'next_chk': 1700000000})
        self.assertEqual(1700000000, self.status()['services']['srv-1/Load']['next_chk'])

    def test_snapshot_while_broks_arrive(self):
        """The status does not change while it is written as JSON."""
        self.feed()
        snapshot = self.module.snapshot()
        before = json.dumps(snapshot)
        self.brok('service_check_result', {'host_name': 'srv-1', 'service_description': 'Load',
                                           'state': 'OK', 'return_code': 0, 'latency': 3.5})
        self.assertEqual(before, json.dumps(snapshot))
        self.assertEqual('OK', self.status()['services']['srv-1/Load']['state'])


class TestDeletedObjects(WebUITest):

    def initial_broks(self, instance_id, names, nb_instances=0):
        self.brok('clean_all_my_instance_id', {'instance_id': instance_id})
        self.brok('program_status', {'instance_id': instance_id, 'nb_instances': nb_instances})
        for name in names:
            self.brok('initial_host_status', {'instance_id': instance_id, 'host_name': name})
            self.brok('initial_service_status', {'instance_id': instance_id, 'host_name': name,
                                                 'service_description': 'Load'})
        self.brok('initial_broks_done', {'instance_id': instance_id})

    def names(self):
        status = self.status()
        hosts = sorted(status['hosts'])
        self.assertEqual([name + '/Load' for name in hosts], sorted(status['services']))
        return hosts

    def test_deleted_host(self):
        self.initial_broks(1, ['srv-1', 'srv-2'])
        self.initial_broks(2, ['srv-3'])
        self.assertEqual(['srv-1', 'srv-2', 'srv-3'], self.names())
        for names, expected in ((['srv-1', 'srv-4'], ['srv-1', 'srv-3', 'srv-4']),
                                ([], ['srv-3'])):
            self.initial_broks(1, names)
            self.initial_broks(2, ['srv-3'])
            self.assertEqual(expected, self.names())

    def test_host_moved_to_another_scheduler(self):
        self.initial_broks(1, ['srv-1', 'srv-2'])
        self.initial_broks(2, ['srv-2', 'srv-3'])
        self.initial_broks(1, ['srv-1'])
        self.assertEqual(['srv-1', 'srv-2', 'srv-3'], self.names())

    def test_host_that_moves_during_a_reload(self):
        """The page did not have it until its new scheduler had sent its objects."""
        clock = [100000.0]
        with mock.patch('time.monotonic', lambda: clock[0]):
            self.initial_broks(1, ['srv-1', 'srv-2', 'srv-4'])
            self.initial_broks(2, ['srv-3'])
            # The next reload: srv-2 moves, and srv-4 is deleted
            clock[0] += 3600
            self.initial_broks(1, ['srv-1'])
            self.assertEqual(['srv-1', 'srv-2', 'srv-3', 'srv-4'], self.names())
            clock[0] += 5
            self.initial_broks(2, ['srv-2', 'srv-3'])
            self.assertEqual(['srv-1', 'srv-2', 'srv-3'], self.names())
            # The other one does not send its objects, because it is stopped for example
            clock[0] += 3600
            self.initial_broks(1, [])
            self.assertEqual(['srv-1', 'srv-2', 'srv-3'], self.names())
            clock[0] += 31
            self.assertEqual(['srv-2', 'srv-3'], self.names())

    def test_host_that_moves_to_a_new_scheduler(self):
        clock = [100000.0]
        with mock.patch('time.monotonic', lambda: clock[0]):
            self.initial_broks(0, ['srv-1', 'srv-2'], 1)
            clock[0] += 3600
            self.initial_broks(0, ['srv-1'], 2)
            clock[0] += 9
            self.assertEqual(['srv-1', 'srv-2'], self.names())
            self.initial_broks(1, ['srv-2'], 2)
            self.assertEqual(['srv-1', 'srv-2'], self.names())
            # The next one never comes: it is down, or another broker has it
            clock[0] += 3600
            self.initial_broks(0, [], 3)
            self.initial_broks(1, ['srv-2'], 3)
            clock[0] += 29
            self.assertEqual(['srv-1', 'srv-2'], self.names())
            clock[0] += 2
            self.assertEqual(['srv-2'], self.names())

    def test_host_that_moves_with_two_reloads_together(self):
        clock = [100000.0]
        with mock.patch('time.monotonic', lambda: clock[0]):
            self.initial_broks(0, ['srv-1', 'srv-2', 'srv-4'], 2)
            self.initial_broks(1, ['srv-3'], 2)
            for new in ({0: ['srv-1'], 1: ['srv-2', 'srv-3', 'srv-4']},
                        {1: ['srv-3', 'srv-4'], 0: ['srv-1', 'srv-2']},
                        {1: ['srv-3'], 0: ['srv-1', 'srv-2', 'srv-4']}):
                clock[0] += 10
                for instance_id, names in new.items():
                    self.initial_broks(instance_id, names, 2)
                    self.assertEqual(['srv-1', 'srv-2', 'srv-3', 'srv-4'], self.names())
            # The second one begins before the end of the first one: wait again
            for _ in range(2):
                clock[0] += 25
                self.initial_broks(0, ['srv-1', 'srv-2'], 2)
                self.assertEqual(['srv-1', 'srv-2', 'srv-3', 'srv-4'], self.names())
            clock[0] += 25
            self.assertEqual(['srv-1', 'srv-2', 'srv-3', 'srv-4'], self.names())
            self.initial_broks(1, ['srv-3', 'srv-4'], 2)
            self.assertEqual(['srv-1', 'srv-2', 'srv-3', 'srv-4'], self.names())

    def test_late_result_of_the_previous_scheduler(self):
        self.initial_broks(1, ['srv-1', 'srv-2'])
        self.initial_broks(2, ['srv-2', 'srv-3'])
        for kind, more in (('host', {}), ('service', {'service_description': 'Load'})):
            for instance_id, output in ((2, 'new'), (1, 'old')):
                self.brok(kind + '_check_result', {'instance_id': instance_id, 'output': output,
                                                   'host_name': 'srv-2', **more})
        status = self.status()
        self.assertEqual('new', status['hosts']['srv-2']['output'])
        self.assertEqual('new', status['services']['srv-2/Load']['output'])
        self.initial_broks(1, ['srv-1'])
        self.assertEqual(['srv-1', 'srv-2', 'srv-3'], self.names())

    def test_scheduler_removed_from_the_configuration(self):
        self.initial_broks(1, ['srv-1', 'srv-2'])
        self.initial_broks(2, ['srv-3'])
        self.brok('clean_all_my_instance_id', {'instance_id': 1, 'removed': True})
        self.assertEqual(['srv-3'], self.names())
        self.assertEqual(['2'], list(self.status()['schedulers']))
        # We may know nothing about it
        self.brok('clean_all_my_instance_id', {'instance_id': 7, 'removed': True})
        self.assertEqual(['srv-3'], self.names())

    def test_silent_scheduler(self):
        for instance_id, name in ((1, 'scheduler-<a>'), (2, 'scheduler-b')):
            self.initial_broks(instance_id, ['srv-%d' % instance_id])
            self.brok('update_program_status', {'instance_id': instance_id,
                                                'instance_name': name})
        schedulers = self.status()['schedulers']
        self.assertEqual({'scheduler-<a>', 'scheduler-b'}, set(schedulers))
        self.assertAlmostEqual(time.time(), schedulers['scheduler-b']['last_news'], delta=60)
        self.assertNotIn('No news from', self.get('/')[1])
        self.assertEqual([], self.status()['without_news'])

        self.module._schedulers[1]['last_news'] -= 100
        page = self.get('/')[1]
        self.assertEqual(1, page.count('No news from'))
        self.assertIn('No news from the scheduler scheduler-&lt;a&gt; for 100 seconds about 1 '
                      'hosts and 1 services', page)
        self.assertNotIn('It works', page)
        self.assertEqual(['scheduler-<a>'], [entry['scheduler']
                                             for entry in self.status()['without_news']])
        self.assertEqual(['srv-1', 'srv-2'], self.names())

    def test_scheduler_known_with_two_configurations(self):
        """scheduler-b is dead, and scheduler-a has the configuration 0 now: nobody runs the 1."""
        def news(instance_id, name, ago):
            self.brok('update_program_status', {'instance_id': instance_id, 'instance_name': name})
            self.module._schedulers[instance_id]['last_news'] -= ago

        for silent, living in ((0, 1), (1, 0)):
            with self.subTest(silent=silent):
                self.module._schedulers.clear()
                self.initial_broks(0, ['srv-1', 'srv-2'] if silent == 0 else ['srv-3'])
                self.initial_broks(1, ['srv-1', 'srv-2'] if silent == 1 else ['srv-3'])
                news(silent, 'scheduler-a', 100)
                news(living, 'scheduler-a', 0)
                status = self.status()
                self.assertEqual({'scheduler-a'}, set(status['schedulers']))
                now = time.time()
                self.assertAlmostEqual(now, status['schedulers']['scheduler-a']['last_news'],
                                       delta=60)
                entry, = status['without_news']
                self.assertAlmostEqual(now - 100, entry.pop('last_news'), delta=60)
                self.assertEqual({'scheduler': 'scheduler-a', 'hosts': 2, 'services': 2}, entry)
                page = self.get('/')[1]
                self.assertEqual(1, page.count('No news from'))
                self.assertIn('No news from the scheduler scheduler-a for 100 seconds about 2 '
                              'hosts and 2 services', page)
                self.assertIn('It works, but with other hosts', page)
                # Then it dies too
                self.module._schedulers[living]['last_news'] -= 80
                page = self.get('/')[1]
                self.assertEqual(2, page.count('No news from'))
                self.assertNotIn('It works', page)

    def test_states_during_the_reload(self):
        """The page is never void, and the last known state is kept."""
        self.initial_broks(1, ['srv-1', 'srv-2'])
        self.brok('host_check_result', {'instance_id': 1, 'host_name': 'srv-2', 'state': 'DOWN'})
        self.brok('program_status', {'instance_id': 1})
        self.brok('initial_host_status', {'instance_id': 1, 'host_name': 'srv-1'})
        self.assertEqual(['srv-1', 'srv-2'], self.names())
        self.assertEqual('DOWN', self.status()['hosts']['srv-2']['state'])

    def test_end_without_beginning(self):
        self.brok('host_check_result', {'instance_id': 1, 'host_name': 'srv-1'})
        self.brok('initial_broks_done', {'instance_id': 1})
        self.assertEqual(['srv-1'], sorted(self.status()['hosts']))


class TestBoundedServer(WebUITest):

    def setUp(self):
        for name, value in (('max_clients', 4), ('idle_timeout', 3), ('max_duration', 5)):
            patcher = mock.patch.object(webui_mod.StatusServer, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()

    def connect(self):
        client = socket.create_connection(('127.0.0.1', self.port), timeout=10)
        self.addCleanup(client.close)
        return client

    def request(self, data):
        client = self.connect()
        client.sendall(data)
        answer = b''
        while True:
            received = client.recv(65536)
            if not received:
                return answer.decode()
            answer += received

    def test_default_limits(self):
        mock.patch.stopall()
        self.assertLessEqual(webui_mod.StatusServer.idle_timeout, 30)
        self.assertLessEqual(webui_mod.StatusServer.max_clients, 64)

    def test_idle_clients(self):
        self.brok('initial_broks_done', {'instance_id': 0})
        threads = threading.active_count()
        with self.assertLogs('Shinken', 'WARNING') as logs:
            clients = [self.connect() for _ in range(12)]
            # The ones above the limit are closed, without a thread
            for client in clients[4:]:
                self.assertEqual(b'', client.recv(1))
        self.assertEqual(1, len(logs.output), logs.output)
        self.assertLessEqual(threading.active_count(), threads + 4)
        # And the others after the timeout: the server answers again
        for client in clients[:4]:
            self.assertEqual(b'', client.recv(1))
        self.assertEqual((200, 'ok\n'), self.get())

    def test_slow_client(self):
        """A byte from time to time does not keep a connection for ever."""
        client = self.connect()
        start = time.monotonic()
        with self.assertRaises(OSError):
            while time.monotonic() - start < 30:
                client.sendall(b'G')
                time.sleep(0.3)
        self.assertLess(time.monotonic() - start, 20)

    def test_paths(self):
        self.brok('initial_broks_done', {'instance_id': 0})
        for path in ('/healthz', '/healthz/', '/healthz?probe=1'):
            self.assertEqual((200, 'ok\n'), self.get(path), path)
        for path in ('/api/status?x=1', '/api/status/', '/?x=1', '//'):
            self.assertEqual(200, self.get(path)[0], path)
        for path in ('/healthzz', '/api', '/..//etc/passwd'):
            self.assertEqual(404, self.get(path)[0], path)

    def test_head(self):
        for path in ('/', '/api/status'):
            head = self.request(b'HEAD %s HTTP/1.0\r\n\r\n' % path.encode())
            headers, _, body = head.partition('\r\n\r\n')
            self.assertIn(' 200 OK', headers.splitlines()[0])
            self.assertIn('Content-Length: ', headers)
            self.assertEqual('', body)

    def test_headers(self):
        headers = self.request(b'GET / HTTP/1.0\r\n\r\n').partition('\r\n\r\n')[0]
        self.assertIn('Server: ShinkenStatus\r\n', headers)
        self.assertNotIn('Python', headers)
        self.assertIn('X-Frame-Options: DENY', headers)
        self.assertIn("frame-ancestors 'none'", headers)
        self.assertIn('Referrer-Policy: no-referrer', headers)


class TestRestart(WebUITest):
    """The port is free for the instance of the next configuration."""

    def manager(self):
        conf = Module({'module_name': 'status-webui', 'module_type': 'status_webui',
                       'port': str(self.port)})
        manager = ModulesManager('broker', MODULES_DIR, [conf])
        manager.modules_assoc = [(conf, webui_mod)]
        self.addCleanup(manager.clear_instances)
        return manager

    def test_new_configuration(self):
        self.module.quit()
        manager = self.manager()
        manager.get_instances()
        self.assertEqual([], manager.to_restart)
        self.brok('initial_broks_done')
        # The broker forgets its modules when the arbiter gives it no configuration
        manager.clear_instances()
        with self.assertRaises(OSError):
            socket.create_connection(('127.0.0.1', self.port), timeout=5)
        new, = manager.get_instances()
        self.assertEqual([], manager.to_restart)
        # This is the page of the new instance
        self.assertEqual(503, self.get()[0])
        new.manage_brok(self.done_brok())
        self.assertEqual(200, self.get()[0])

    def done_brok(self):
        brok = Brok('initial_broks_done', {'instance_id': 0})
        brok.prepare()
        return brok

    def test_restart_after_an_error(self):
        """The external modules have a copy of the listening socket."""
        inherited = os.dup(self.module._server.fileno())
        self.addCleanup(os.close, inherited)
        self.module.manage_brok(self.done_brok())
        self.module.init()
        self.assertEqual((200, 'ok\n'), self.get())

    def test_quit_twice(self):
        self.module.quit()
        self.module.quit()
        self.module.init()


if __name__ == '__main__':
    unittest.main()
