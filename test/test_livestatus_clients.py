#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""What Thruk, Multisite and NagVis ask (from test_livestatus.py of mod-livestatus)."""

import json
import os
import time

from shinken_modules import LivestatusTest, independent_checks
from shinken_test import unittest

from shinken.brok import Brok

REQUESTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'livestatus_requests.txt')


def client_requests():
    """The recorded requests of real clients."""
    with open(REQUESTS, encoding='utf-8') as requests:
        return [paragraph for paragraph in requests.read().strip().split('\n\n')
                if paragraph.startswith('GET ')]


class ClientsTest(LivestatusTest):

    def setUp(self):
        super(ClientsTest, self).setUp()
        self.host = self.find_host('test_host_0')
        self.router = self.find_host('test_router_0')
        self.svc = self.find_service('test_host_0', 'test_ok_0')
        independent_checks(self.host, self.router, self.svc)

    def run_checks(self, count, host, router, svc, output=''):
        """Exit status of the check of each object."""
        names = ('UP', 'DOWN', 'DOWN')
        self.checks(count, (self.host, host, names[host]), (self.router, router, names[router]),
                    (self.svc, svc, output or ('OK', 'WARNING', 'BAD')[svc]))

    def service_command(self, name, arguments):
        self.command('[%d] %s;test_host_0;test_ok_0;%s' % (time.time(), name, arguments))

    def fixed_downtime(self, comment='blablub'):
        now = int(time.time())
        self.service_command('SCHEDULE_SVC_DOWNTIME',
                             '%d;%d;1;0;600;lausser;%s' % (now, now + 600, comment))


class TestClientRequests(ClientsTest):
    """Every recorded request gets a complete and valid answer."""

    def setUp(self):
        super(TestClientRequests, self).setUp()
        self.run_checks(3, 0, 0, 2)
        self.fixed_downtime()
        self.command('[%d] ADD_HOST_COMMENT;test_host_0;1;lausser;hcomment' % time.time())
        self.run_checks(1, 0, 0, 2)

    def test_recorded_requests(self):
        requests = client_requests()
        self.assertGreater(len(requests), 70)
        for request in requests:
            with self.subTest(request=request):
                answer = self.ask(request + '\nOutputFormat: json\nResponseHeader: fixed16\n')
                header, body = answer[:16], answer[16:]
                self.assertEqual(('200', len(body)), (header[:3], int(header[3:])))
                rows = json.loads(body)
                self.assertIsInstance(rows, list)
                columns = [line for line in request.split('\n') if line.startswith('Columns:')]
                if columns and 'Stats:' not in request:
                    width = len(columns[0].split()) - 1
                    self.assertEqual({width}, {len(row) for row in rows} or {width})
                answer = self.ask(request + '\nOutputFormat: csv\nResponseHeader: fixed16\n'
                                  'Separators: 10 59 44 124\n')
                self.assertEqual(('200', len(answer) - 16), (answer[:3], int(answer[3:15])))


class TestThruk(ClientsTest):

    def test_status(self):
        rows = self.rows('GET status\nColumns: accept_passive_host_checks enable_notifications '
                         'execute_host_checks interval_length livestatus_version program_version\n')
        self.assertEqual(1, len(rows))
        self.assertEqual([1, 1, 1, 60], rows[0][:4])
        self.assertTrue(rows[0][4] and rows[0][5])

    def test_tactical_overview(self):
        self.run_checks(2, 0, 0, 2)
        self.assertEqual([[2, 2, 0, 2, 0, 1]], self.rows(
            'GET hosts\nStats: name !=\nStats: check_type = 0\nStats: check_type = 1\n'
            'Stats: has_been_checked = 1\nStats: state = 0\nStatsAnd: 2\n'
            'Stats: has_been_checked = 1\nStats: state = 1\nStatsAnd: 2\n'
            'Stats: name = test_host_0\nStats: notifications_enabled = 1\nStatsAnd: 2\n'))

    def test_hostgroup_summary(self):
        request = ('GET hostgroups\nFilter: name = up\nColumns: name num_services_pending '
                   'num_services_ok num_services_warn num_services_crit num_services_unknown '
                   'worst_service_state worst_service_hard_state\n')
        self.run_checks(1, 0, 0, 0)
        self.run_checks(1, 0, 0, 1)
        self.assertEqual([['up', 0, 0, 1, 0, 0, 1, 0]], self.rows(request))
        self.run_checks(3, 0, 0, 1)
        self.assertEqual([['up', 0, 0, 1, 0, 0, 1, 1]], self.rows(request))

    def test_servicegroups(self):
        self.assertIn(['ok', 'All Ok Services', [['test_host_0', 'test_ok_0']]],
                      self.rows('GET servicegroups\nColumns: name alias members\n'))

    def test_downtimes(self):
        now = int(time.time())
        self.command('[%d] SCHEDULE_SVC_DOWNTIME;test_host_0;test_warning_00;%d;%d;0;0;180;lausser;'
                     'unknown service' % (now, now, now + 180))
        self.command('[%d] SCHEDULE_HOST_DOWNTIME;test_host_0;%d;%d;0;0;180;lausser;blablubhost'
                     % (now, now, now + 180))
        self.run_checks(1, 0, 0, 0)
        self.assertEqual([['lausser', 'blablubhost', 'test_host_0', '']], self.rows(
            'GET downtimes\nFilter: service_description =\n'
            'Columns: author comment host_name service_description\n'))
        self.assertEqual([], self.rows('GET downtimes\nFilter: service_description !=\n'))

    def test_comments(self):
        self.fixed_downtime()
        self.run_checks(1, 0, 0, 0)
        self.assertEqual(1, len(self.sched.comments))
        self.service_command('ADD_SVC_COMMENT', '1;lausser;comment')
        self.run_checks(1, 0, 0, 0)
        ids = [comment.id for comment in self.svc.comments]
        self.assertEqual(2, len(ids))
        request = ('GET services\nColumns: comments host_comments host_is_executing is_executing\n'
                   'Filter: service_description !=\nResponseHeader: fixed16\n')
        body = '[[%s,[],0,0]]\n' % json.dumps(ids, separators=(',', ':'))
        self.assertEqual('200 %11d\n%s' % (len(body), body),
                         self.ask(request + 'OutputFormat: json\n').replace(', ', ','))
        body = '%d,%d;;0;0\n' % tuple(ids)
        self.assertEqual('200 %11d\n%s' % (len(body), body), self.ask(request))
        self.assertEqual(
            [['(Nagios Process)', 2, 0, 0, 'test_host_0', ids[0], 0, 'test_ok_0', 0, 2],
             ['lausser', 1, 0, 0, 'test_host_0', ids[1], 1, 'test_ok_0', 1, 2]],
            self.rows('GET comments\nColumns: author entry_type expires expire_time host_name id '
                      'persistent service_description source type\nFilter: service_description !=\n'
                      'Filter: service_description =\nOr: 2\n'))

    def test_expanded_urls(self):
        def column(table, name, host_name):
            return self.rows('GET %s\nColumns: %s\nFilter: host_name = %s\n'
                             % (table, name, host_name))[0][0]
        self.assertRegex(column('services', 'action_url', 'test_host_0'),
                         r'^/[a-z]*/pnp/index.php\?host=\$HOSTNAME\$&srv=\$SERVICEDESC\$$')
        self.assertRegex(column('services', 'action_url_expanded', 'test_host_0'),
                         r'^/[a-z]*/pnp/index.php\?host=test_host_0&srv=test_ok_0$')
        self.assertEqual('../../docs/images/tip.gif?host=test_host_0&srv=test_ok_0',
                         column('services', 'icon_image_expanded', 'test_host_0'))
        self.assertRegex(column('services', 'notes_url_expanded', 'test_host_0'),
                         r'^/[a-z]*/wiki/doku.php/test_host_0/test_ok_0$')
        self.assertRegex(column('hosts', 'action_url_expanded', 'test_host_0'),
                         r'^/[a-z]*/pnp/index.php\?host=test_host_0$')
        self.assertEqual('../../docs/images/switch.png?host=test_router_0',
                         column('hosts', 'icon_image_expanded', 'test_router_0'))
        self.assertRegex(column('hosts', 'notes_url_expanded', 'test_host_0'),
                         r'^/[a-z]*/wiki/doku.php/test_host_0$')

    def test_action_url_with_popup(self):
        self.svc.action_url = (
            "/pnp4nagios/index.php/graph?host=$HOSTNAME$&srv=$SERVICEDESC$' class='tips' "
            "rel='/pnp4nagios/index.php/popup?host=$HOSTNAME$&srv=$SERVICEDESC$")
        self.sched.get_and_register_status_brok(self.svc)
        self.update_broker()
        self.assertEqual([[self.svc.action_url,
                           "/pnp4nagios/index.php/graph?host=test_host_0&srv=test_ok_0' "
                           "class='tips' rel='/pnp4nagios/index.php/popup?host=test_host_0"
                           "&srv=test_ok_0"]],
                         self.rows('GET services\nColumns: action_url action_url_expanded\n'))

    def test_custom_variables(self):
        # The names and the values come in the same order
        (name, names, values), = self.rows(
            'GET hosts\nColumns: host_name custom_variable_names custom_variable_values\n'
            'Filter: host_name = test_host_0\n')
        self.assertEqual({'OSTYPE': 'gnulinux', 'OSLICENSE': 'gpl'}, dict(zip(names, values)))
        self.assertEqual('test_host_0;test_ok_0;CUSTNAME;custvalue\n', self.ask(
            'GET services\nColumns: host_name service_description custom_variable_names '
            'custom_variable_values\nFilter: host_name = test_host_0\n'))

    def test_search_a_custom_variable(self):
        conditions = {
            '= OSTYPE gnulinux': 1, '= OSTYPE GnuLinux': 0, '=~ OSTYPE GnuLinux': 1,
            '~ OSTYPE ^gnu': 1, '~ OSTYPE ^linux': 0, '~~ OSTYPE ^GNU.*X$': 1,
            '~ OSLICENSE linux': 0, '= ostype gnulinux': 0, '= OTHER gnulinux': 0,
            '!= OSTYPE gnulinux': 0, '!= OSTYPE windows': 1, '!~~ OSTYPE GNU': 0,
            '!= OSTYPE': 1, '= OSTYPE': 0, '= OTHER': 1, '~~ OTHER ^$': 1}
        for condition, count in conditions.items():
            for table, column in (('hosts', 'custom_variables'),
                                  ('hostsbygroup', 'custom_variables'),
                                  ('services', 'host_custom_variables')):
                for output in ('csv', 'json', 'python'):
                    with self.subTest(table=table, condition=condition, output=output):
                        answer = self.ask('GET %s\nFilter: host_name = test_host_0\nFilter: %s %s\n'
                                          'Columns: host_name\nOutputFormat: %s\n'
                                          % (table, column, condition, output))
                        self.assertEqual(count, min(1, answer.count('test_host_0')), answer)
        for value, names in (('custvalue', [['test_ok_0']]), ('other', [])):
            self.assertEqual(names, self.rows('GET services\nColumns: description\n'
                                              'Filter: custom_variables = CUSTNAME %s\n' % value))

    def test_separators_after_the_filter(self):
        # The order of the headers of a request does not matter
        self.run_checks(1, 0, 0, 0)
        separators = 'Separators: 10 59 44 47\n'
        for table, condition in (
                ('hosts', 'custom_variables = OSTYPE gnulinux'),
                ('hosts', 'custom_variables ~ OSTYPE ^gnu'),
                ('services', 'host_custom_variables = OSTYPE gnulinux'),
                ('hosts', 'services_with_state >= test_ok_0/0/1')):
            for output in ('csv', 'json'):
                with self.subTest(table=table, condition=condition, output=output):
                    request = 'GET %s\nColumns: host_name\nOutputFormat: %s\n' % (table, output)
                    line = 'Filter: %s\n' % condition
                    answers = {self.ask(request + separators + line),
                               self.ask(request + line + separators)}
                    self.assertEqual({'test_host_0\n' if output == 'csv' else '[["test_host_0"]]\n'},
                                     answers)

    def test_empty_stats(self):
        self.assertEqual('0;0;0\n', self.ask(
            'GET hosts\nFilter: has_been_checked = 10\nFilter: check_type = 10\n'
            'Stats: sum percent_state_change\nStats: min percent_state_change\n'
            'Stats: max percent_state_change\n'))

    def test_pnp_path(self):
        services = 'GET services\nColumns: host_name service_description pnpgraph_present\n'
        hosts = 'GET hosts\nColumns: host_name pnpgraph_present\n'
        pnp_path = self.livestatus_broker.pnp_path
        self.assertFalse(os.path.exists(pnp_path))
        self.assertEqual('test_host_0;test_ok_0;0\n', self.ask(services))
        os.makedirs(os.path.join(pnp_path, 'test_host_0'))
        self.assertEqual('test_host_0;test_ok_0;0\n', self.ask(services))
        for name in ('_HOST_.xml', 'test_ok_0.xml'):
            open(os.path.join(pnp_path, 'test_host_0', name), 'w').close()
        self.assertEqual('test_host_0;test_ok_0;1\n', self.ask(services))
        self.assertLines('test_router_0;0\ntest_host_0;1\n', self.ask(hosts))


class TestNagVis(ClientsTest):
    """The livestatus backend of NagVis 1.9 counts the fresh and the stale states of a group."""

    def counts(self, table, state, end):
        request = 'GET %s\n' % table
        for freshness in ('< 1.5', '>= 1.5'):
            request += ('Stats: state = %d\nStats: has_been_checked != 0\n'
                        'Stats: scheduled_downtime_depth = 0\nStats: staleness %s\n'
                        'StatsAnd: 4\n' % (state, freshness))
        return self.rows(request + end)

    def test_staleness(self):
        self.run_checks(1, 0, 0, 2)
        # Only the scheduler has the global parameters in its classes, a real broker does not
        for item in (self.host, self.svc):
            self.addCleanup(setattr, item.__class__, 'interval_length', 60)
            del item.__class__.interval_length
        host = self.livestatus_broker.rg.hosts.find_by_name('test_host_0')
        for interval, age, staleness in ((5, 0, 0), (5, 300, 1), (5, 600, 2), (0, 180, 3)):
            with self.subTest(interval=interval, age=age):
                for item in [host] + host.services:
                    item.check_interval = interval
                    item.last_chk = int(time.time()) - age
                for table in ('hosts', 'services'):
                    value = self.rows('GET %s\nColumns: staleness\n'
                                      'Filter: host_name = test_host_0\n' % table)[0][0]
                    self.assertAlmostEqual(staleness, value, delta=0.1)
                counts = [0, 1] if staleness > 1.5 else [1, 0]
                self.assertIn(['up'] + counts, self.counts(
                    'hostsbygroup', 0, 'Filter: groups >= up\nColumns: hostgroup_name\n'))
                self.assertIn(['ok'] + counts, self.counts(
                    'servicesbygroup', 2, 'Filter: groups >= ok\nColumns: servicegroup_name\n'))
                self.assertEqual([['test_host_0'] + counts], self.counts(
                    'services', 2, 'Filter: host_groups >= up\nColumns: host_name\n'))


class TestThrukLogs(ClientsTest):

    TYPES = ''.join('Filter: type = %s\n' % kind for kind in (
        'SERVICE ALERT', 'HOST ALERT', 'SERVICE FLAPPING ALERT', 'HOST FLAPPING ALERT',
        'SERVICE DOWNTIME ALERT', 'HOST DOWNTIME ALERT')) + 'Or: 6\n'

    def history(self, warning='WARNING', comment='blablub'):
        """Some alerts and a downtime. Returns the time filters around them."""
        start = time.time()
        self.run_checks(3, 0, 0, 1, warning)
        self.fixed_downtime(comment)
        self.run_checks(1, 0, 0, 0)
        self.service_command('ADD_SVC_COMMENT', '1;lausser;comment')
        time.sleep(1)
        self.run_checks(1, 0, 0, 0)
        self.run_checks(3, 2, 0, 0)
        time.sleep(1)
        self.run_checks(3, 0, 0, 0)
        return 'Filter: time >= %d\nFilter: time <= %d\n' % (start, time.time())

    def test_service_history(self):
        period = self.history()
        rows = self.rows(
            'GET log\nColumns: time type options state\n' + period + self.TYPES +
            'Filter: host_name = test_host_0\nFilter: service_description = test_ok_0\nAnd: 3\n'
            'Filter: type ~ starting...\nFilter: type ~ shutting down...\nOr: 3\n'
            'Filter: current_service_description !=\nFilter: service_description =\n'
            'Filter: host_name !=\nAnd: 2\nFilter: service_description =\n'
            'Filter: host_name =\nAnd: 2\nOr: 3')
        self.assertEqual(3, len([row for row in rows if row[1] == 'SERVICE ALERT']))
        self.assertIn(['SERVICE DOWNTIME ALERT', 'test_host_0;test_ok_0;STARTED; Service has '
                       'entered a period of scheduled downtime', 0], [row[1:] for row in rows])

    def test_hard_host_alerts(self):
        period = self.history()
        rows = self.rows(
            'GET log\nFilter: options ~ ;HARD;\nFilter: type = HOST ALERT\n' + period +
            'Filter: current_service_description !=\nFilter: service_description =\n'
            'Filter: host_name !=\nAnd: 2\nFilter: service_description =\nFilter: host_name =\n'
            'And: 2\nOr: 3\nColumns: state state_type host_name service_description '
            'current_host_groups current_service_groups plugin_output\n')
        self.assertEqual([[1, 'HARD', 'test_host_0', '', 'DOWN'],
                          [0, 'HARD', 'test_host_0', '', 'UP']],
                         [row[:4] + row[6:] for row in rows])
        self.assertEqual(['allhosts', 'hostgroup_01', 'up'], sorted(rows[0][4]))

    def test_current_service_history_with_accents(self):
        period = self.history('WARNINGé', 'blablubé')
        columns = 'GET log\nColumns: type options state current_host_name\n' + period
        service = ('Filter: current_host_name = test_host_0\n'
                   'Filter: current_service_description = test_ok_0\nAnd: 2\n')
        rows = self.rows(columns + self.TYPES + service)
        self.assertIn(['SERVICE ALERT', 'test_host_0;test_ok_0;WARNING;HARD;2;WARNINGé', 1,
                       'test_host_0'], rows)
        self.assertEqual(rows, [row for row in self.rows(columns + service)
                                if row[0].endswith('ALERT')])

    def test_options_with_colons(self):
        output = 'error: timeout: 10 s'
        period = self.history(output)
        rows = self.rows('GET log\nColumns: options plugin_output message\n' + period +
                         'Filter: type = SERVICE ALERT\nFilter: state = 1\n')
        self.assertTrue(rows)
        for options, plugin_output, message in rows:
            self.assertTrue(options.endswith(';' + output), options)
            self.assertEqual(output, plugin_output)
            self.assertTrue(message.endswith('SERVICE ALERT: ' + options), message)

    def test_current_groups(self):
        now = int(time.time())
        commands = ['[%d] EXTERNAL COMMAND: [%d] %s' % (now, now, name)
                    for name in ('DISABLE_NOTIFICATIONS', 'STOP_EXECUTING_SVC_CHECKS')]
        for command in commands:
            self.livestatus_broker.manage_brok(Brok('log', {'log': command}))
        self.run_checks(1, 0, 0, 1)
        rows = self.rows('GET log\nFilter: current_host_name =\n'
                         'Filter: current_service_description =\nAnd: 2\n'
                         'Columns: message current_service_groups\n')
        self.assertEqual([[command, []] for command in commands],
                         [row for row in rows if 'EXTERNAL COMMAND' in row[0]])
        rows = self.rows('GET log\nColumns: current_host_name current_service_description '
                         'current_host_groups current_service_groups\nFilter: time >= %d\n'
                         'Filter: current_host_name = test_host_0\n'
                         'Filter: current_service_description = test_ok_0\nAnd: 2\n'
                         'Filter: type = SERVICE ALERT\n' % (now - 3600))
        self.assertEqual(1, len(rows))
        self.assertEqual(['test_host_0', 'test_ok_0'], rows[0][:2])
        self.assertEqual(['allhosts', 'hostgroup_01', 'up'], sorted(rows[0][2]))
        self.assertEqual(['ok', 'servicegroup_01', 'servicegroup_02'], sorted(rows[0][3]))


if __name__ == '__main__':
    unittest.main()
