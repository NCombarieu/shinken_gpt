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

from shinken_modules import LivestatusTest
from shinken_test import unittest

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
