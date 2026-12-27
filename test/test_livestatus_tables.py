#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Livestatus tables and queries (from test_livestatus.py of mod-livestatus)."""

import copy
import socket
import time

from shinken_modules import LivestatusTest, independent_checks, livestatus_mod
from shinken_test import unittest

from livestatus.livestatus_query import LiveStatusQuery
from livestatus.mapping import table_class_map
from shinken.brok import Brok
from shinken.objects.brokerlink import BrokerLink
from shinken.objects.contact import Contact
from shinken.objects.contactgroup import Contactgroup
from shinken.objects.pollerlink import PollerLink
from shinken.objects.reactionnerlink import ReactionnerLink
from shinken.objects.schedulerlink import SchedulerLink
from shinken.objects.timeperiod import Timeperiod

DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']


class SmallConfigTest(LivestatusTest):
    """One router, one host behind it, one service on the host."""

    def setUp(self):
        super(SmallConfigTest, self).setUp()
        self.host = self.find_host('test_host_0')
        self.router = self.find_host('test_router_0')
        self.svc = self.find_service('test_host_0', 'test_ok_0')

    def downtime(self, comment='blablub', duration=180, fixed=0, author='lausser'):
        now = int(time.time())
        self.command('[%d] SCHEDULE_SVC_DOWNTIME;test_host_0;test_ok_0;%d;%d;%d;0;%d;%s;%s'
                     % (now, now, now + duration, fixed, duration, author, comment))


class TestLivestatusQueries(SmallConfigTest):

    def test_get_request_encoding(self):
        server_side, client_side = socket.socketpair()
        with server_side, client_side:
            thread = livestatus_mod.LiveStatusClientThread(
                server_side, ('192.0.2.1', 50000), self.livestatus_broker)
            client_side.settimeout(20)
            client_side.sendall('GET testééé\nResponseHeader: fixed16\n\n'.encode())
            client_side.shutdown(socket.SHUT_WR)
            thread.start()
            with client_side.makefile(encoding='utf-8') as answer:
                self.assertIn("'testééé'", answer.read())
            thread.join(20)

    def test_check_type(self):
        request = ('GET services\nColumns: host_name service_description state check_type\n'
                   'Filter: host_name = test_host_0\nFilter: description = test_ok_0\n'
                   'OutputFormat: csv\n')
        self.checks(1, (self.host, 0, 'UP'), (self.router, 0, 'UP'), (self.svc, 2, 'CRIT'))
        # The last check was an active check -> check_type=0
        self.assertEqual('test_host_0;test_ok_0;2;0\n', self.ask(request))
        self.command('[%d] PROCESS_SERVICE_CHECK_RESULT;test_host_0;test_ok_0;1;WARN' % time.time())
        self.checks(1)
        self.checks(1)  # one run to get the result, one to consume it
        self.assertEqual('test_host_0;test_ok_0;1;1\n', self.ask(request))
        self.checks(1, (self.svc, 2, 'CRIT'))
        self.assertEqual('test_host_0;test_ok_0;2;0\n', self.ask(request))

    def test_errors(self):
        self.all_up()
        # Attribute and operator missing
        request = 'GET hosts\nColumns: name state\nResponseHeader: fixed16\n'
        self.assertEqual("452          55\nCompletely invalid GET request 'invalid Filter header'"
                         '\n', self.ask(request + 'Filter: localhost\n'))
        # Unknown table
        self.assertEqual("404          51\nInvalid GET request, no such table 'hostshundsglu'\n",
                         self.ask(request.replace('hosts', 'hostshundsglu')))

    def test_bad_column(self):
        self.all_up()
        request = ('GET services\nColumns: host_name wrdlbrmpft description\n'
                   'Filter: host_name = test_host_0\nKeepAlive: on\nResponseHeader: off\n')
        self.assertEqual('test_host_0;;test_ok_0\n', self.ask(request + 'OutputFormat: csv\n'))
        self.assertEqual('[["test_host_0","","test_ok_0"]]\n',
                         self.ask(request + 'OutputFormat: json\n'))

    def test_childs(self):
        self.all_up()
        request = 'GET hosts\nColumns: childs\nFilter: name = %s\nResponseHeader: fixed16\n'
        self.assertEqual('200           3\n""\n', self.ask(request % 'test_host_0'))
        self.assertEqual('200          12\ntest_host_0\n', self.ask(request % 'test_router_0'))

    def test_parents(self):
        self.assertLines('test_router_0;\ntest_host_0;test_router_0\n',
                         self.ask('GET hosts\nColumns: host_name parents\n'))

    def test_servicesbyhostgroup(self):
        self.all_up()
        columns = ('GET servicesbyhostgroup\n%s'
                   'Columns: hostgroup_name host_name service_description groups\n')
        expected = ''.join('%s;test_host_0;test_ok_0;servicegroup_02,servicegroup_01,ok\n' % group
                           for group in ('allhosts', 'hostgroup_01', 'up'))
        self.assertLines(expected, self.ask(columns % ''))
        # The filter chooses the services, which come once for each group
        self.assertLines(expected, self.ask(columns % 'Filter: host_groups >= allhosts\n'))

    def test_hostsbygroup(self):
        self.all_up()
        self.assertLines(
            'name;hostgroup_name\ntest_host_0;allhosts\ntest_host_0;hostgroup_01\n'
            'test_host_0;up\ntest_router_0;allhosts\ntest_router_0;router\n',
            self.ask('GET hostsbygroup\nColumns: host_name hostgroup_name\nColumnHeaders: on\n'
                     'Filter: groups >= allhosts\n'))

    def test_delegate_to_host(self):
        self.all_up()
        request = ('GET services\nColumns: host_name description state state_type plugin_output '
                   'host_state host_state_type host_plugin_output\nFilter: host_state != 0\n')
        self.assertEqual('\n', self.ask(request))
        independent_checks(self.host, self.router, self.svc)
        self.checks(3, (self.host, 2, 'DOWN'), (self.router, 0, 'UP'), (self.svc, 2, 'BAD'))
        self.assertEqual('test_host_0;test_ok_0;2;1;BAD;1;1;DOWN\n', self.ask(request))

    def test_worst_service_of_the_host(self):
        self.checks(3, (self.host, 0, 'UP'), (self.router, 0, 'UP'), (self.svc, 2, 'BAD'))
        columns = 'host_worst_service_state host_worst_service_hard_state'
        for table, rows in (('services', 1), ('servicesbygroup', 3), ('servicesbyhostgroup', 3)):
            with self.subTest(table=table):
                request = 'GET %s\nColumns: %s\n' % (table, columns)
                self.assertEqual([[2, 2]] * rows, self.rows(request))
                self.assertEqual([], self.rows(request + 'Filter: host_worst_service_state = 0\n'))
        self.assertEqual([[2, 2]], self.rows(
            'GET hosts\nColumns: %s\nFilter: name = test_host_0\n' % columns))

    def test_table_name_before_a_column(self):
        """It can be cut off, but every column can be asked with its own name."""
        for table, (_, cls) in table_class_map.items():
            query = LiveStatusQuery(self.livestatus_broker.datamgr, None, None, None, None, None)
            query.table = table
            for name in cls.lsm_columns:
                with self.subTest(table=table, column=name):
                    found = query.strip_table_from_column(name)
                    self.assertTrue(hasattr(cls, 'lsm_' + found), found)

    def test_unknown_column(self):
        """Multisite asks the num_hosts_* of a host, see livestatus_requests.txt: it must
        get the other columns, not an error."""
        answer = self.ask('GET hosts\nColumns: name num_hosts_crit alias\n'
                          'Filter: name = test_host_0\nResponseHeader: fixed16\n')
        self.assertEqual('200          18\ntest_host_0;;up_0', answer.rstrip('\n'))

    def test_filters(self):
        independent_checks(self.host, self.router, self.svc)
        self.checks(2, (self.host, 0, 'UP'), (self.router, 0, 'UP'), (self.svc, 2, 'BAD'))
        self.assertLines('name;alias\ntest_contact;test_contact_alias\n',
                         self.ask('GET contacts\nColumns: name alias\nColumnHeaders: on\n'))
        columns = 'GET services\nColumns: host_name description state\n'
        self.assertEqual('host_name;description;state\ntest_host_0;test_ok_0;2\n',
                         self.ask(columns + 'Filter: state = 2\nColumnHeaders: on\n'))
        self.assertEqual('test_host_0;test_ok_0;2\n', self.ask(columns + 'Filter: state = 2\n'))
        self.assertEqual('\n', self.ask(columns + 'Filter: state = 0\n'))
        self.downtime()
        self.update_broker()
        self.checks(1, (self.svc, 0, 'OK'))
        self.checks(3, (self.svc, 2, 'BAD'))
        self.assertEqual('test_host_0;test_ok_0;1\n', self.ask(
            'GET services\nColumns: host_name description scheduled_downtime_depth\n'
            'Filter: state = 2\nFilter: scheduled_downtime_depth = 1\n'))
        self.assertEqual('test_host_0;test_ok_0;2\n', self.ask(
            columns + 'Filter: state = 2\nFilter: in_notification_period = 1\nAnd: 2\n'
            'Filter: state = 0\nOr: 2\nFilter: host_name = test_host_0\n'
            'Filter: description = test_ok_0\nAnd: 3\nFilter: contacts >= harri\n'
            'Filter: contacts >= test_contact\nOr: 3\n'))
        stats = 'GET services\n' + ''.join('Stats: state = %d\n' % state for state in range(4))
        self.assertEqual('0;0;1;0\n', self.ask(stats))
        self.assertEqual('0;0;1;0\n', self.ask(stats + 'Filter: contacts >= test_contact\n'))
        self.assertEqual([[['test_contact'], ['test_contact']]], self.rows(
            'GET services\nFilter: description = test_ok_0\nFilter: host_name = test_host_0\n'
            'Columns: contacts contact_groups\n'))

    def test_modified_attributes(self):
        independent_checks(self.host)
        request = ('GET services\n'
                   'Columns: host_name description modified_attributes modified_attributes_list\n'
                   'Filter: host_name = test_host_0\nFilter: description = test_ok_0\n')
        good = ((self.host, 0, 'UP'), (self.svc, 0, 'OK'))
        self.checks(2, *good)
        self.assertEqual('test_host_0;test_ok_0;0;\n', self.ask(request))
        self.command('[%d] DISABLE_SVC_CHECK;test_host_0;test_ok_0' % time.time())
        self.checks(2, *good)
        self.assertEqual('test_host_0;test_ok_0;2;active_checks_enabled\n', self.ask(request))
        self.command('[%d] DISABLE_SVC_NOTIFICATIONS;test_host_0;test_ok_0' % time.time())
        self.checks(2, *good)
        self.assertLines('test_host_0;test_ok_0;3;notifications_enabled,active_checks_enabled\n',
                         self.ask(request))

    def test_json(self):
        independent_checks(self.host, self.router, self.svc)
        self.checks(2, (self.host, 0, 'UP'), (self.router, 0, 'UP'), (self.svc, 2, 'BAD'))
        request = 'GET services\nColumns: host_name description state\nOutputFormat: json\n'
        self.assertEqual('[["test_host_0","test_ok_0",2]]\n', self.ask(request))
        self.assertEqual('[["host_name","description","state"],["test_host_0","test_ok_0",2]]\n',
                         self.ask(request + 'ColumnHeaders: on\n'))

    def test_limit(self):
        request = 'GET hosts\nColumns: host_name\n'
        self.assertLines('test_host_0\ntest_router_0\n', self.ask(request))
        # The hosts are sorted by name
        self.assertEqual('test_host_0\n', self.ask(request + 'Limit: 1\n'))

    def test_display_name(self):
        self.all_up()
        self.assertEqual('test_host_0;test_host_0\n', self.ask(
            'GET hosts\nFilter: name = test_host_0\nColumns: name display_name'))
        self.assertEqual('test_ok_0;test_host_0;test_ok_0\n', self.ask(
            'GET services\nFilter: host_name = test_host_0\nFilter: description = test_ok_0\n'
            'Columns: description host_name display_name'))

    def test_downtimes_ref(self):
        self.all_up()
        self.downtime()
        self.update_broker(True)
        self.assertRegex(self.ask('GET downtimes\n'
                                  'Columns: host_name service_description id comment\n'),
                         r'^test_host_0;test_ok_0;[0-9]+;blablub\n$')

    def test_event_handlers(self):
        self.assertEqual('test_host_0;test_ok_0;1;eventhandler\n', self.ask(
            'GET services\nColumns: host_name service_description event_handler_enabled '
            'event_handler\nFilter: host_name = test_host_0\nFilter: description = test_ok_0\n'))
        self.assertEqual('test_host_0;1;eventhandler\n', self.ask(
            'GET hosts\nColumns: host_name event_handler_enabled event_handler\n'
            'Filter: host_name = test_host_0\n'))


class TestLivestatusTables(SmallConfigTest):

    def test_columns_table(self):
        types = {(table, name): kind for _, name, table, kind in self.rows('GET columns\n')}
        for table, name, kind in (('hosts', 'name', 'string'), ('services', 'state', 'int'),
                                  ('columns', 'type', 'string'), ('hosts', 'latency', 'float'),
                                  ('hostgroups', 'members', 'list')):
            self.assertEqual(kind, types[table, name])

    def check_satellites(self, table, columns, links):
        """The satellites of a table, then the same ones after an update."""
        for link in links:
            link.alive = True
            self.sched.add(link.get_initial_status_brok())
        self.sched.get_new_broks()
        for brok in self.sched.broks:
            self.livestatus_broker.manage_brok(brok)
        del self.sched.broks[:]
        self.update_broker()
        before = self.rows('GET %s\nColumns: %s\n' % (table, columns))
        links[-1].alive = False
        self.livestatus_broker.manage_brok(links[-1].get_update_status_brok())
        return sorted(before), sorted(self.rows('GET %s\nColumns: %s\n' % (table, columns)))

    def test_schedulers(self):
        links = [SchedulerLink({'scheduler_name': name, 'address': address, 'spare': spare})
                 for name, address, spare in (('scheduler-1', 'localhost', '0'),
                                              ('scheduler-2', 'othernode', '1'))]
        before, after = self.check_satellites(
            'schedulers', 'name address alive port spare weight', links)
        self.assertEqual([['scheduler-1', 'localhost', 1, 7768, 0, 1],
                          ['scheduler-2', 'othernode', 1, 7768, 1, 1]], before)
        self.assertEqual([['scheduler-1', 'localhost', 1, 7768, 0, 1],
                          ['scheduler-2', 'othernode', 0, 7768, 1, 1]], after)

    def test_other_satellites(self):
        for table, name, port, cls in (('reactionners', 'reactionner', 7769, ReactionnerLink),
                                       ('pollers', 'poller', 7771, PollerLink),
                                       ('brokers', 'broker', 7772, BrokerLink)):
            links = [cls({name + '_name': name + '-1', 'address': 'localhost', 'spare': '0'}),
                     cls({name + '_name': name + '-2', 'address': 'othernode', 'spare': '1'})]
            before, after = self.check_satellites(table, 'name address alive port spare', links)
            self.assertEqual([[name + '-1', 'localhost', 1, port, 0],
                              [name + '-2', 'othernode', 1, port, 1]], before)
            self.assertEqual([[name + '-1', 'localhost', 1, port, 0],
                              [name + '-2', 'othernode', 0, port, 1]], after)

    def test_same_headers_for_every_table(self):
        """Filter, Limit and Columns hold for any table, not for hosts and services only."""
        now = int(time.time())
        for i in range(2):
            for host in ('test_host_0', 'test_router_0'):
                self.command('[%d] SCHEDULE_HOST_DOWNTIME;%s;%d;%d;1;0;60;admin;text %d'
                             % (now, host, now + 60, now + 120, i))
        self.checks(1)
        for table, name, cls in (
                ('schedulers', 'scheduler', SchedulerLink), ('pollers', 'poller', PollerLink),
                ('reactionners', 'reactionner', ReactionnerLink),
                ('brokers', 'broker', BrokerLink)):
            self.check_satellites(table, 'name', [
                cls({name + '_name': name + '-' + i, 'address': 'localhost', 'spare': '0'})
                for i in '12'])
        for i in range(2):
            self.livestatus_broker.manage_brok(Brok('log', {
                'log': '[%d] HOST ALERT: test_host_0;DOWN;HARD;%d;text' % (now, i)}))
        for host in self.rg.hosts:
            host.is_problem = True
        config = copy.copy(next(iter(self.rg.configs.values())))
        config.program_start = 1
        self.rg.configs['other'] = config
        self.rg.contacts['other'] = Contact({'contact_name': 'other'})
        self.rg.contactgroups['other'] = Contactgroup({'contactgroup_name': 'other'})
        self.rg.timeperiods['other'] = Timeperiod({'timeperiod_name': 'other'})
        self.rg.before_publish()

        for table, column, value in (
                ('hosts', 'name', 'test_host_0'), ('services', 'description', 'test_ok_0'),
                ('hostgroups', 'name', 'router'), ('servicegroups', 'name', 'ok'),
                ('contacts', 'name', 'other'), ('contactgroups', 'name', 'other'),
                ('commands', 'name', 'notify-host'), ('timeperiods', 'name', 'other'),
                ('comments', 'host_name', 'test_host_0'), ('downtimes', 'comment', 'text 1'),
                ('schedulers', 'name', 'scheduler-1'), ('pollers', 'name', 'poller-2'),
                ('reactionners', 'name', 'reactionner-1'), ('brokers', 'name', 'broker-2'),
                ('hostsbygroup', 'hostgroup_name', 'router'),
                ('servicesbygroup', 'servicegroup_name', 'ok'),
                ('servicesbyhostgroup', 'hostgroup_name', 'up'),
                ('problems', 'source', 'test_host_0'), ('status', 'program_start', 1),
                ('log', 'attempt', 1), ('columns', 'table', 'hosts')):
            with self.subTest(table=table):
                request = 'GET %s\nColumns: %s\n' % (table, column)
                rows = self.rows(request)
                if table != 'services':  # there is only one
                    self.assertLess(1, len(rows))
                self.assertEqual(rows[:1], self.rows(request + 'Limit: 1\n'))
                self.assertEqual([], self.rows(request + 'Limit: 0\n'))
                expected = [row for row in rows if row == [value]]
                self.assertTrue(expected)
                if table != 'services':
                    self.assertNotEqual(expected, rows)
                self.assertEqual(expected, self.rows(
                    request + 'Filter: %s = %s\n' % (column, value)))
                # What the Stats count has no limit
                self.assertEqual([[len(expected)]], self.rows(
                    'GET %s\nStats: %s = %s\nLimit: 1\n' % (table, column, value)))

    def test_every_column_has_its_type(self):
        now = int(time.time())
        for kind, name in (('HOST', 'test_host_0'), ('SVC', 'test_host_0;test_ok_0')):
            self.command('[%d] SCHEDULE_%s_DOWNTIME;%s;%d;%d;1;0;60;admin;text'
                         % (now, kind, name, now, now + 120))
        self.checks(2, (self.svc, 2, 'BAD | a=1'), (self.host, 0, 'UP | a=1'))
        for table, link in (
                ('schedulers', SchedulerLink({'scheduler_name': 'a', 'address': 'localhost'})),
                ('pollers', PollerLink({'poller_name': 'a', 'address': 'localhost'})),
                ('brokers', BrokerLink({'broker_name': 'a', 'address': 'localhost'})),
                ('reactionners', ReactionnerLink({'reactionner_name': 'a',
                                                  'address': 'localhost'}))):
            self.check_satellites(table, 'name', [link])
        python_types = {int: int, bool: int, float: (int, float), str: str, list: list}
        failed_columns = LiveStatusQuery.failed_columns
        for table, (_, cls) in table_class_map.items():
            if table is None:
                continue
            failed_columns.clear()
            header, *rows = self.rows('GET %s\nColumnHeaders: on\n' % table)
            self.assertTrue(rows, table)
            for name, values in zip(header, zip(*rows)):
                datatype = getattr(cls, 'lsm_' + name).datatype
                for value in values:
                    if (table, name) != ('problems', 'source'):  # a list for a service
                        self.assertIsInstance(value, python_types[datatype], (table, name))
            if table not in ('comments', 'downtimes', 'log'):  # about a host or a service
                self.assertEqual([], [column.description for column in failed_columns], table)

    def test_column_headers_without_columns(self):
        for table in ('hosts', 'commands'):
            names = self.ask('GET %s\nLimit: 1\nColumnHeaders: on\n' % table).split('\n')[0]
            self.assertIn(';name', ';' + names)
            for headers, expected in (('', True), ('ColumnHeaders: on\n', True),
                                      ('ColumnHeaders: off\n', False)):
                lines = self.ask('GET %s\nLimit: 2\n%s' % (table, headers)).strip('\n').split('\n')
                self.assertEqual(expected, lines[0] == names, (table, headers))
                self.assertEqual(2 + expected, len(lines), (table, headers))

    def test_latency_under_a_second(self):
        host = self.rg.hosts.find_by_name('test_host_0')
        svc = self.rg.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')
        self.assertTrue(svc)
        host.latency, svc.latency = 0.25, 0.5
        self.assertEqual([[0.25]], self.rows(
            'GET hosts\nColumns: latency\nFilter: name = test_host_0\n'))
        self.assertEqual([[0.5, 0.25]], self.rows(
            'GET services\nColumns: latency host_latency\nFilter: latency > 0.4\n'))

    def values(self, table, columns, name):
        return self.rows('GET %s\nColumns: %s\nFilter: name = %s\n'
                         % (table, ' '.join(columns), name))[0]

    def test_periods_of_a_contact(self):
        columns = ['host_notification_period', 'in_host_notification_period',
                   'service_notification_period', 'in_service_notification_period']
        self.assertEqual(['24x7', 1, '24x7', 1], self.values('contacts', columns, 'test_contact'))
        self.assertEqual([1], self.values('timeperiods', ['in'], '24x7'))
        never = Timeperiod({'timeperiod_name': 'never'})
        self.rg.timeperiods['never'] = never
        self.rg.before_publish()
        self.assertEqual([0], self.values('timeperiods', ['in'], 'never'))
        contact = self.rg.contacts.find_by_name('test_contact')
        way = copy.copy(contact.notificationways[0])
        way.host_notification_period = never
        contact.notificationways = [way]
        self.assertEqual(['never', 0, '24x7', 1], self.values('contacts', columns, 'test_contact'))
        # One of its ways is enough to notify him
        other = copy.copy(way)
        other.host_notification_period = way.service_notification_period
        contact.notificationways = [way, other]
        self.assertEqual(['24x7,never', 1, '24x7', 1],
                         self.values('contacts', columns, 'test_contact'))
        # The log has the columns of the contact too
        self.livestatus_broker.manage_brok(Brok('log', {
            'log': '[%d] HOST NOTIFICATION: test_contact;test_host_0;DOWN;notify-host;text'
                   % time.time()}))
        self.assertEqual([['test_contact', '24x7,never']], self.rows(
            'GET log\nColumns: current_contact_name current_contact_host_notification_period\n'
            'Filter: contact_name = test_contact\n'))

    def test_numbers_of_the_states(self):
        columns = ['state', 'last_state', 'state_type', 'last_hard_state']

        def states():
            return (self.values('hosts', columns + ['hard_state'], 'test_host_0'),
                    self.rows('GET services\nColumns: %s\n' % ' '.join(columns))[0])
        self.assertEqual(([0] * 5, [0] * 4), states())
        independent_checks(self.host, self.svc)
        self.svc.max_check_attempts = self.host.max_check_attempts = 3
        self.checks(1, (self.host, 2, 'DOWN'), (self.svc, 1, 'BAD'))
        self.assertEqual(([1, 0, 0, 0, 0], [1, 0, 0, 0]), states())
        self.checks(1, (self.host, 2, 'DOWN'), (self.svc, 3, 'BAD'))
        self.assertEqual(([1, 1, 0, 0, 0], [3, 1, 0, 0]), states())
        self.checks(2, (self.host, 2, 'DOWN'), (self.svc, 2, 'BAD'))
        self.assertEqual(([1, 1, 1, 1, 1], [2, 2, 1, 2]), states())

    def test_custom_variables_of_a_contact(self):
        columns = ['custom_variables', 'custom_variable_names', 'custom_variable_values']
        self.assertEqual([[], [], []], self.values('contacts', columns, 'test_contact'))
        self.command('[1] CHANGE_CUSTOM_CONTACT_VAR;test_contact;_TEAM;night')
        self.checks(1)
        self.assertEqual([[['TEAM', 'night']], ['TEAM'], ['night']],
                         self.values('contacts', columns, 'test_contact'))

    def test_next_notification(self):
        def dates():
            return [self.rows('GET %s\nColumns: last_notification next_notification\n'
                              'Filter: host_name = test_host_0\nLimit: 1\n' % table)[0]
                    for table in ('hosts', 'hostsbygroup', 'services')]
        # Only the scheduler has the global parameters in its classes, a real broker does not
        for item in (self.host, self.svc):
            cls = item.__class__
            self.addCleanup(setattr, cls, 'interval_length', cls.interval_length)
        self.checks(1, (self.host, 2, 'DOWN'), (self.svc, 2, 'BAD'))
        self.assertEqual([[0, 0]] * 3, dates())
        self.checks(3, (self.host, 2, 'DOWN'), (self.svc, 2, 'BAD'))
        for item in (self.host, self.svc):
            item.notification_interval = 30
            del item.__class__.interval_length
        self.host.last_notification = self.svc.last_notification = 1000000000
        self.sched.get_and_register_status_brok(self.host)
        self.sched.get_and_register_status_brok(self.svc)
        self.update_broker()
        self.assertEqual([[1000000000, 1000001800]] * 3, dates())
        for item in (self.host, self.svc):
            item.notification_interval = 0  # once
            self.sched.get_and_register_status_brok(item)
        self.update_broker()
        self.assertEqual([[1000000000, 0]] * 3, dates())

    def test_type_of_the_acknowledgement(self):
        def types():
            return [self.rows('GET %s\nColumns: %sacknowledged %sacknowledgement_type\n'
                              'Filter: host_name = test_host_0\n' % (table, prefix, prefix))[0]
                    for table, prefix in (('hosts', ''), ('services', ''), ('services', 'host_'))]
        self.checks(3, (self.host, 2, 'DOWN'), (self.svc, 2, 'BAD'))
        self.assertEqual([[0, 0]] * 3, types())
        self.command('[1] ACKNOWLEDGE_HOST_PROBLEM;test_host_0;2;0;1;me;sticky')
        self.command('[1] ACKNOWLEDGE_SVC_PROBLEM;test_host_0;test_ok_0;1;0;0;me;normal')
        self.checks(1)
        self.assertEqual([[1, 2], [1, 1], [1, 2]], types())
        self.command('[1] REMOVE_HOST_ACKNOWLEDGEMENT;test_host_0')
        self.command('[1] REMOVE_SVC_ACKNOWLEDGEMENT;test_host_0;test_ok_0')
        self.checks(1)
        self.assertEqual([[0, 0]] * 3, types())

    def test_columns_without_a_value_before(self):
        self.checks(1, (self.svc, 1, 'BAD'))
        host = self.rg.hosts.find_by_name('test_host_0')
        host.initial_state = 'd'
        setattr(host, '3d_coords', '1.5,2,-3')
        service = self.rg.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')
        service.initial_state = 'u'
        service.source_problems = [host]
        self.assertEqual(
            [1, 1.5, 2, -3, 1, [['test_ok_0', 1, 1, 'BAD']]], self.values('hosts', [
                'initial_state', 'x_3d', 'y_3d', 'z_3d', 'total_services', 'services_with_info'],
                'test_host_0'))
        self.assertEqual([[3, ['test_host_0']]], self.rows(
            'GET services\nColumns: initial_state source_problems\n'))

    def test_table_of_columns(self):
        rows = self.rows('GET columns\n')
        self.assertEqual([
            ['A description of the column', 'description', 'columns', 'string'],
            ['The name of the column within the table', 'name', 'columns', 'string'],
            ['The name of the table', 'table', 'columns', 'string'],
            ['The data type of the column (int, float, string, list)', 'type', 'columns',
             'string']], rows[:4])
        self.assertEqual(len(rows), len({(table, name) for _, name, table, _ in rows}))
        self.assertIn(['acknowledged', 'int'], self.rows(
            'GET columns\nColumns: name type\nFilter: table = hosts\n'))

    def test_all_columns_of_a_satellite_table(self):
        self.check_satellites('pollers', 'name', [
            PollerLink({'poller_name': 'poller-1', 'address': 'localhost', 'spare': '0'})])
        self.assertEqual('address;alive;name;port;spare\nlocalhost;0;poller-1;7771;0\n',
                         self.ask('GET pollers\n'))

    def test_parent_child_dependency_lists(self):
        def dependencies(table, column, host_name):
            return self.ask('GET %s\nColumns: %s\nFilter: host_name = %s\n'
                            % (table, column, host_name))
        self.assertEqual('test_router_0\n',
                         dependencies('hosts', 'parent_dependencies', 'test_host_0'))
        self.assertEqual('test_host_0\n',
                         dependencies('hosts', 'child_dependencies', 'test_router_0'))
        self.assertEqual('test_host_0/test_ok_0\n',
                         dependencies('hosts', 'child_dependencies', 'test_host_0'))
        self.assertEqual('test_host_0\n',
                         dependencies('services', 'parent_dependencies', 'test_host_0'))

    def test_problems(self):
        # The dependencies matter here: only the check results are forced.
        self.checks(4, (self.host, 2, 'DOWN'), (self.router, 2, 'DOWN'), (self.svc, 2, 'BAD'))
        rows = self.ask('GET problems\n').split('\n')
        self.assertEqual('impacts;source', rows[0])
        # Same members in the scheduler and here, the root problem included
        self.assertTrue(self.router.is_problem)
        self.assertIn('test_host_0/test_ok_0,test_host_0;test_router_0', rows)

    def test_problems_and_impacts_of_hosts(self):
        for item in (self.host, self.router):
            item.checks_in_progress = []
        self.checks(1, (self.router, 0, 'UP'), (self.host, 0, 'UP'))
        self.checks(5, (self.router, 1, 'DOWN'))
        self.assertEqual(('DOWN', 'HARD'), (self.router.state, self.router.state_type))
        self.assertLines('test_router_0;0;\ntest_host_0;1;test_router_0\n',
                         self.ask('GET hosts\nColumns: host_name is_impact source_problems\n'))
        self.assertLines('test_router_0;1;test_host_0,test_host_0/test_ok_0\ntest_host_0;0;\n',
                         self.ask('GET hosts\nColumns: host_name is_problem impacts\n'))
        # Thruk counts the services with the slash, and filters on the same text
        self.assertEqual([[['test_host_0', 'test_host_0/test_ok_0']]], [
            [sorted(row[0])] for row in self.rows(
                'GET hosts\nColumns: impacts\nFilter: impacts >= test_host_0/test_ok_0\n')])
        self.assertEqual([['test_ok_0', ['test_router_0']]], self.rows(
            'GET services\nColumns: description source_problems\n'
            'Filter: source_problems >= test_router_0\n'))

    def test_hostgroup_alias(self):
        self.assertEqual(self.sched.hostgroups.find_by_name('hostgroup_01').alias,
                         self.rg.hostgroups.find_by_name('hostgroup_01').alias)
        self.all_up()
        self.assertEqual('test_host_0;up_0;allhosts;All Hosts\n'
                         'test_host_0;up_0;hostgroup_01;hostgroup_alias_01\n'
                         'test_host_0;up_0;up;All Up Hosts\n', self.ask(
                             'GET hostsbygroup\n'
                             'Columns: host_name host_alias hostgroup_name hostgroup_alias\n'
                             'Filter: host_name = test_host_0\n'))
        self.assertEqual('test_host_0;allhosts;test_ok_0|0|1;test_ok_0\n'
                         'test_host_0;hostgroup_01;test_ok_0|0|1;test_ok_0\n'
                         'test_host_0;up;test_ok_0|0|1;test_ok_0\n', self.ask(
                             'GET hostsbygroup\nColumns: host_name hostgroup_name '
                             'host_services_with_state host_services\n'
                             'Filter: host_name = test_host_0\n'))

    def test_in_periods(self):
        # The timeperiods are changed in the module: broks only carry names.
        host = self.rg.hosts.find_by_name('test_host_0')
        now = int(time.time())
        time.sleep(3600 * 12 - now % 60 + (0 if 0 < time.localtime(now + 43200)[3] < 23 else 7200))
        moment = time.localtime(time.time() + 60)
        name = DAYS[moment[6]]
        for prop, period in (
                ('notification_period', '%s 00:00-%02d:%02d' % (name, moment[3], moment[4])),
                ('check_period', '%s %02d:%02d-23:59' % (name, moment[3], moment[4]))):
            timeperiod = Timeperiod()
            timeperiod.resolve_daterange(timeperiod.dateranges, period)
            setattr(host, prop, timeperiod)
        request = ('GET hosts\nColumns: host_name in_notification_period in_check_period\n'
                   'Filter: host_name = test_host_0\nResponseHeader: fixed16\n')
        time.sleep(5)
        self.assertEqual('200          16\ntest_host_0;1;0\n', self.ask(request))
        time.sleep(60)
        # One minute later it is the other way round
        self.assertEqual('200          16\ntest_host_0;0;1\n', self.ask(request))


class TestLivestatusStatsGroupBy(SmallConfigTest):

    def test_statsgroupby(self):
        self.all_up()
        self.checks(1, (self.svc, 1, 'W'))
        self.assertEqual('test_host_0;1;0;1;0;0\n', self.ask(
            'GET services\nFilter: contacts >= test_contact\nStats: state != 9999\n'
            'Stats: state = 0\nStats: state = 1\nStats: state = 2\nStats: state = 3\n'
            'StatsGroupBy: host_name\n'))
        # Only the values which exist have a line
        self.assertEqual('1;1\n', self.ask(
            'GET services\nStats: state != 9999\nStatsGroupBy: state\n'))

    def test_log_grouped_by_columns(self):
        self.all_up()
        independent_checks(self.host, self.router)
        self.checks(4, (self.router, 1, 'D'), (self.host, 1, 'D'), (self.svc, 1, 'W'))
        self.checks(1, (self.router, 0, 'U'), (self.host, 0, 'U'), (self.svc, 0, 'O'))
        self.checks(1, (self.router, 1, 'D'), (self.host, 0, 'U'), (self.svc, 2, 'C'))
        self.assertLines(
            'test_host_0;;1;3;0;0;3\ntest_router_0;;1;4;0;0;4\ntest_host_0;test_ok_0;1;2;1;0;3\n',
            self.ask('GET log\nColumns: host_name service_description\n'
                     'Filter: log_time >= 1292256802\nFilter: class = 1\n'
                     'Stats: state = 0\nStats: state = 1\nStats: state = 2\nStats: state = 3\n'
                     'Stats: state != 0\nLimit: 1001\n'))


class TestLivestatusManyParents(LivestatusTest):

    config = 'etc/shinken_problem_impact.cfg'

    def test_parents_and_childs(self):
        self.all_up()
        self.assertLines('test_router_0;;test_host_0,test_host_1\n'
                         'test_router_1;;test_host_0,test_host_1\n'
                         'test_host_0;test_router_0,test_router_1;\n'
                         'test_host_1;test_router_0,test_router_1;\n',
                         self.ask('GET hosts\nColumns: host_name parents childs\n'))


if __name__ == '__main__':
    unittest.main()
