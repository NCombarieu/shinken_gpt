#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""What a contact may see (from test_livestatus_authuser.py of mod-livestatus).

host    contacts of the host        services and their contacts
dbsrv1  adm                         connect: oradba cc, alertlog: oradba
dbsrv2  adm                         connect: oradba cc, alertlog: oradba
dbsrv3  adm winadm oradba           connect: oradba cc, alertlog: oradba
dbsrv4  adm mydba                   connect: mydba cc, alertlog: mydba
dbsrv5  adm winadm mydba            connect: mydba cc, alertlog: mydba
www1    adm web                     http: web cc, errorlog: web
www2    adm winadm web              http: web cc, errorlog: web, autosvc: (host contacts)

adm: adm1 adm2 adm3, winadm: bill steve, oradba: oradba1 oradba2,
mydba: mydba1 mydba2, web: web1 web2, cc: cc1 cc2 cc3
"""

import time
import types

from shinken.brok import Brok

from shinken_modules import LivestatusTest
from shinken_test import unittest

from livestatus.livestatus_query_metainfo import HINT_SERVICES_BY_GROUP
from livestatus.livestatus_regenerator import itersorted

ORACLE = ('app_db_oracle_check_alertlog', 'app_db_oracle_check_connect')


class AuthUserTest(LivestatusTest):

    config = 'etc/shinken_livestatus_authuser.cfg'

    def setUp(self):
        super(AuthUserTest, self).setUp()
        self.all_up()

    def visible(self, contact, table, columns, *headers):
        """Sorted rows that a contact sees; one column gives a flat list."""
        rows = sorted(self.rows('GET %s\nAuthUser: %s\nColumns: %s\n%s\n' % (
            table, contact, columns, '\n'.join(headers))))
        return rows if ' ' in columns else [row[0] for row in rows]


class TestLooseServices(AuthUserTest):
    """Default: the contact of a host sees its services."""

    module_params = {'group_authorization': 'strict'}

    def test_itersorted(self):
        def names(items, contact):
            return sorted(item.get_full_name() if hasattr(item, 'get_full_name')
                          else item.get_name()
                          for item in items.__itersorted__({'target': 0, 'authuser': contact}))
        self.assertEqual(['dbsrv1', 'dbsrv2', 'dbsrv3', 'dbsrv4', 'dbsrv5', 'www1', 'www2'],
                         sorted(host.host_name for host in self.rg.hosts.__itersorted__()))
        self.assertEqual(['dbsrv3'], names(self.rg.hosts, 'oradba1'))
        self.assertEqual(['dbsrv4', 'dbsrv5'], names(self.rg.hosts, 'mydba2'))
        self.assertEqual([], names(self.rg.services, 'adm0'))
        self.assertEqual(15, len(names(self.rg.services, 'adm1')))
        self.assertEqual(['windows'], names(self.rg.hostgroups, 'bill'))

    def test_big_group(self):
        """The ids of the group are not each compared with all the ones of the contact."""
        class Id(int):
            comparisons = 0
            __hash__ = int.__hash__

            def __eq__(self, other):
                Id.comparisons += 1
                return int(self) == int(other)

        services = types.SimpleNamespace(
            items={i: 'service %d' % i for i in range(1000)},
            _id_contact_heap={'bill': [Id(i) for i in range(0, 1000, 2)]},
            _id_by_servicegroup_name_heap={'big': [Id(i) for i in range(300, 1000)]})
        hints = {'target': HINT_SERVICES_BY_GROUP, 'servicegroup_name': 'big', 'authuser': 'bill'}
        self.assertEqual(['service %d' % i for i in range(300, 1000, 2)],
                         list(itersorted(services, hints)))
        self.assertLess(Id.comparisons, 5000)
        self.assertEqual([], list(itersorted(services, dict(hints, authuser='nobody'))))

    def test_hosts(self):
        self.assertEqual(['dbsrv3'], self.visible('oradba1', 'hosts', 'name'))
        self.assertEqual(['dbsrv3', 'dbsrv5', 'www2'], self.visible('bill', 'hosts', 'name'))
        self.assertEqual([], self.visible('nobody', 'hosts', 'name'))

    def test_services(self):
        self.assertEqual(
            [['www2', ['app_web_apache_check_errorlog', 'app_web_apache_check_http',
                       'os_windows_check_autosvc']]],
            [[name, sorted(services)] for name, services in
             self.visible('bill', 'hosts', 'name services', 'Filter: name = www2')])
        self.assertEqual([], self.visible('bill', 'hosts', 'name', 'Filter: name = www1'))
        self.assertEqual([], self.visible('cc1', 'hosts', 'name', 'Filter: name = www2'))
        self.assertEqual(['app_web_apache_check_http'],
                         self.visible('cc1', 'services', 'description', 'Filter: host_name = www2'))
        self.assertEqual(7, len(self.visible('cc1', 'services', 'description')))
        self.assertEqual(15, len(self.visible('adm1', 'services', 'description')))

    def test_strict_groups(self):
        # Every host of the group is needed to see the group
        self.assertEqual(['windows'], self.visible('bill', 'hostgroups', 'name'))
        self.assertEqual(['web'], self.visible('web1', 'hostgroups', 'name'))
        self.assertEqual(6, len(self.visible('adm1', 'hostgroups', 'name')))

    def test_tables_without_limit(self):
        for table in ('contacts', 'contactgroups', 'commands', 'timeperiods'):
            with self.subTest(table=table):
                names = sorted(row[0] for row in self.rows('GET %s\nColumns: name\n' % table))
                self.assertTrue(names)
                self.assertEqual(names, self.visible('bill', table, 'name'))
                self.assertEqual(names, self.visible('nobody', table, 'name'))

    def test_members_of_groups(self):
        self.assertEqual([['oracle', host, service] for host in ('dbsrv1', 'dbsrv2', 'dbsrv3')
                          for service in ORACLE],
                         self.visible('oradba1', 'servicesbygroup',
                                      'servicegroup_name host_name service_description'))
        self.assertEqual([['all', 'www1'], ['all', 'www2'], ['linux', 'www1'], ['web', 'www1'],
                          ['web', 'www2'], ['windows', 'www2']],
                         self.visible('web1', 'hostsbygroup', 'hostgroup_name host_name'))
        self.assertEqual([[group, host, service] for group, hosts in (
                              ('all', ('dbsrv1', 'dbsrv2', 'dbsrv3')),
                              ('linux', ('dbsrv1', 'dbsrv2')),
                              ('oracle', ('dbsrv1', 'dbsrv2', 'dbsrv3')),
                              ('windows', ('dbsrv3',)))
                          for host in hosts for service in ORACLE],
                         self.visible('oradba1', 'servicesbyhostgroup',
                                      'hostgroup_name host_name service_description'))

    def test_comments_and_downtimes(self):
        now = int(time.time())
        for host, service in (('dbsrv1', ''), ('dbsrv3', ''), ('www2', ''),
                              ('dbsrv1', ORACLE[0]), ('dbsrv1', ORACLE[1]),
                              ('www2', 'os_windows_check_autosvc')):
            kind, name = ('SVC', host + ';' + service) if service else ('HOST', host)
            self.command('[%d] ADD_%s_COMMENT;%s;1;admin;text' % (now, kind, name))
            self.command('[%d] SCHEDULE_%s_DOWNTIME;%s;%d;%d;1;0;3600;admin;text' % (
                now, kind, name, now + 3600, now + 7200))
        self.checks(1)
        for contact, visible in (
                ('oradba1', [['dbsrv1', ORACLE[0]], ['dbsrv1', ORACLE[1]], ['dbsrv3', '']]),
                ('bill', [['dbsrv3', ''], ['www2', ''], ['www2', 'os_windows_check_autosvc']]),
                ('cc1', [['dbsrv1', ORACLE[1]]]),
                ('nobody', [])):
            for table in ('comments', 'downtimes'):
                with self.subTest(contact=contact, table=table):
                    rows = self.visible(contact, table, 'host_name service_description')
                    # A downtime adds a comment too
                    self.assertEqual(
                        sorted(visible * 2) if table == 'comments' else visible, rows)
                    self.assertEqual([[len(rows)]], self.rows(
                        'GET %s\nAuthUser: %s\nStats: host_name !=\n' % (table, contact)))
        self.assertEqual(6, len(self.rows('GET downtimes\nColumns: id\n')))
        self.assertEqual([['dbsrv3']], self.rows(
            'GET downtimes\nAuthUser: oradba1\nColumns: host_name\n'
            'Filter: service_description =\n'))

    def test_log(self):
        now = int(time.time())
        lines = [
            'HOST ALERT: dbsrv1;DOWN;HARD;1;down',
            'HOST ALERT: dbsrv3;DOWN;HARD;1;down',
            'SERVICE ALERT: dbsrv1;%s;CRITICAL;HARD;1;no connection' % ORACLE[1],
            'SERVICE ALERT: www2;os_windows_check_autosvc;WARNING;HARD;1;stopped',
            'HOST ALERT: removed;DOWN;HARD;1;down',
            'HOST NOTIFICATION: cc1;removed;DOWN;notify-host;down',
            'EXTERNAL COMMAND: [%d] DISABLE_NOTIFICATIONS;dbsrv3' % now,
        ]
        for line in lines:
            self.livestatus_broker.manage_brok(Brok('log', {'log': '[%d] %s' % (now, line)}))
        for contact, visible in (
                ('oradba1', lines[1:3]), ('bill', [lines[1], lines[3]]),
                ('cc1', [lines[2], lines[5]]), ('adm1', lines[:4]), ('nobody', [])):
            with self.subTest(contact=contact):
                headers = ('Filter: time >= %d' % (now - 3600), 'Filter: type !=')
                self.assertEqual(sorted('[%d] %s' % (now, line) for line in visible),
                                 self.visible(contact, 'log', 'message', *headers))
        # The lines which are not visible do not count
        self.assertEqual(1, len(self.visible('bill', 'log', 'message', 'Limit: 1')))
        self.assertEqual([[2]], self.rows('GET log\nAuthUser: bill\nStats: state > 0\n'))
        self.assertLess(6, len(self.rows('GET log\nColumns: message\n')))


class TestRequireAuthUser(AuthUserTest):

    module_params = {'require_authuser': '1'}

    def test_refused_without_contact(self):
        for table in ('hosts', 'log', 'status', 'hosts\nWaitObject: www1\nWaitTimeout: 1'):
            self.assertEqual('Forbidden: the AuthUser header is required\n',
                             self.ask('GET %s\nColumns: name\n' % table))
        self.assertEqual(['dbsrv3'], self.visible('oradba1', 'hosts', 'name'))


class TestStrictServices(AuthUserTest):
    """A service is only for its own contacts."""

    module_params = {'service_authorization': 'strict'}

    def test_services(self):
        self.assertEqual(['os_windows_check_autosvc'], self.visible(
            'bill', 'services', 'description', 'Filter: host_name = www2'))
        self.assertEqual(['app_web_apache_check_http'],
                         self.visible('cc1', 'services', 'description', 'Filter: host_name = www2'))
        self.assertEqual(7, len(self.visible('cc1', 'services', 'description')))
        self.assertEqual(['os_windows_check_autosvc'],
                         self.visible('adm1', 'services', 'description'))


class TestLooseGroups(AuthUserTest):
    """One host of the group is enough to see the group."""

    module_params = {'group_authorization': 'loose'}

    def test_hostgroups(self):
        self.assertEqual(['all', 'linux', 'web', 'windows'],
                         self.visible('web1', 'hostgroups', 'name'))
        self.assertIn('windows', self.visible('bill', 'hostgroups', 'name'))


if __name__ == '__main__':
    unittest.main()
