#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Answers must not depend on the hints which spare a full scan of the objects.

From test_livestatus_hints.py and test_long_livestatus.py of mod-livestatus.
"""

import json
from unittest import mock

from shinken_modules import BigLivestatusTest
from shinken_test import unittest

from livestatus.livestatus_query_metainfo import (
    HINT_HOST, HINT_HOSTS, HINT_HOSTS_BY_GROUP, HINT_NONE, HINT_SERVICE, HINT_SERVICES,
    HINT_SERVICES_BY_GROUP, HINT_SERVICES_BY_HOST, HINT_SERVICES_BY_HOSTGROUP,
    HINT_SERVICES_BY_HOSTS, LiveStatusQueryMetainfo)


class TestHints(BigLivestatusTest):

    size = {'routers': 2, 'hosts': 20, 'services': 10}

    def check(self, count, request):
        """The right number of rows, and the same rows without any hint."""
        # The second one restricts nothing, but could defeat the choice of a hint
        for text in (request, request + 'Filter: host_name !=\n'):
            self.assertEqual(count, len(self.rows(text)), text)
            self.same_without_hints(text)

    def same_without_hints(self, request):
        rows = self.rows(request)
        with mock.patch.object(LiveStatusQueryMetainfo, 'choose_hint'):
            expected = self.rows(request)
        self.assertEqual(sorted(json.dumps(row) for row in expected),
                         sorted(json.dumps(row) for row in rows), request)
        return rows

    def test_services_of_a_list(self):
        self.check(5, 'GET services\n' + ''.join(
            'Filter: host_name = test_host_%03d\nFilter: service_description = test_ok_02\nAnd: 2\n'
            % number for number in range(5)) + 'Or: 5\nColumns: host_name description\n')

    def test_services_by_hosts(self):
        self.check(50, 'GET services\n' + ''.join(
            'Filter: host_name = test_host_%03d\n' % number for number in range(5)) +
            'Or: 5\nColumns: host_name description state\n')

    def test_services_by_host(self):
        self.check(10, 'GET services\nFilter: host_name = test_host_010\nColumns: description\n')

    def test_one_service(self):
        service = ('Filter: host_name = test_host_005\nFilter: description = test_ok_00\n')
        columns = 'GET services\nColumns: host_name description\n'
        self.assertEqual([['test_host_005', 'test_ok_00']],
                         self.same_without_hints(columns + service))
        self.assertEqual(199, len(self.same_without_hints(columns + service + 'And: 2\nNegate:\n')))
        # Negate is only for the last filter: the nine other services of the host
        self.assertEqual(9, len(self.same_without_hints(columns + service + 'Negate:\n')))

    def test_one_host(self):
        self.check(1, 'GET hosts\nFilter: host_name = test_host_010\nColumns: name\n')

    def test_hosts_of_a_list(self):
        self.check(3, 'GET hosts\nFilter: name = test_host_001\nFilter: name = test_host_002\n'
                      'Filter: name = test_host_003\nOr: 3\nColumns: name\n')

    def test_hosts_by_group(self):
        self.check(2, 'GET hosts\nFilter: host_groups >= test\nColumns: name\n')

    def test_services_by_hostgroup(self):
        self.check(20, 'GET services\nFilter: host_groups >= test\n'
                       'Columns: host_name description\n')

    def test_services_by_group(self):
        self.check(2, 'GET services\nFilter: groups >= test\nColumns: host_name description\n')

    def test_members_by_group(self):
        # One row for each group of the member: test, up and hostgroup_nn
        groups = sum(len(host.hostgroups) for host in
                     self.sched.hostgroups.find_by_name('test').members)
        self.check(groups * 10, 'GET servicesbyhostgroup\nFilter: host_groups >= test\n'
                                'Columns: hostgroup_name host_name description\n')
        self.check(groups, 'GET hostsbygroup\nFilter: host_groups >= test\n'
                           'Columns: hostgroup_name host_name\n')

    def test_or_with_another_filter(self):
        self.check(22, 'GET hosts\nFilter: name = test_host_000\nFilter: alias ~ .\nOr: 2\n'
                       'Columns: name\n')
        self.check(22, 'GET hosts\nFilter: groups >= up\nFilter: alias ~ .\nOr: 2\n'
                       'Columns: name\n')
        self.check(29, 'GET services\nFilter: host_name = test_host_005\n'
                       'Filter: description = test_ok_00\nOr: 2\nColumns: host_name description\n')
        # 20 services of two hosts, 40 services 00 and 05 of all of them, 4 of both
        self.check(56, 'GET services\nFilter: groups >= test\nFilter: host_groups >= test\n'
                       'Filter: groups >= servicegroup_01\nOr: 2\nOr: 2\nFilter: state = 0\n'
                       'Columns: host_name description\n')

    def test_choice_of_the_hint(self):
        for target, table, filters in (
                (HINT_NONE, 'hosts', ''),
                (HINT_HOST, 'hosts', 'name = a\nalias ~ .'),
                (HINT_HOST, 'hostsbygroup', 'host_name = a'),
                (HINT_HOSTS, 'hosts', 'name = a\nname = b\nname = c\nOr: 2\nOr: 2\nstate = 0'),
                (HINT_NONE, 'hosts', 'name = a\nstate = 0\nOr: 2'),
                (HINT_NONE, 'hosts', 'name = a\nNegate:'),
                (HINT_NONE, 'hosts', 'name != a'),
                (HINT_HOSTS_BY_GROUP, 'hosts', 'host_groups >= a\nstate = 0\nAnd: 2\nstate = 1'),
                (HINT_SERVICES_BY_HOST, 'services', 'host_name = a\nstate = 0\nstate = 1\nOr: 2'),
                (HINT_SERVICES_BY_HOSTS, 'services', 'host_name = a\nhost_name = b\nOr: 2'),
                (HINT_SERVICE, 'services', 'host_name = a\nservice_description = b\nstate = 0'),
                (HINT_SERVICES, 'services', 'host_name = a\ndescription = b\nAnd: 2\n'
                                            'description = d\nhost_name = c\nAnd: 2\nOr: 2'),
                (HINT_NONE, 'services', 'host_name = a\ndescription = b\nAnd: 2\nstate = 0\nOr: 2'),
                (HINT_SERVICES_BY_GROUP, 'services', 'groups >= a\nhost_name ~ x'),
                (HINT_SERVICES_BY_HOSTGROUP, 'servicesbyhostgroup', 'host_groups >= a\nstate = 0')):
            request = 'GET %s\n%s' % (table, ''.join(
                line if line.endswith(':') or line.startswith(('Or', 'And')) else 'Filter: ' + line
                for line in filters.splitlines(True)))
            with self.subTest(request=request):
                self.assertEqual(target, LiveStatusQueryMetainfo(request).query_hints['target'])


class TestBigTables(BigLivestatusTest):
    """Counters and groups (from test_long_livestatus.py)."""

    def setUp(self):
        super(TestBigTables, self).setUp()
        # Two soft states then a hard one: 1 critical, 1 warning, 1 unknown
        results = [(self.find_service('test_host_005', name), status, 'x') for name, status in (
            ('test_critical_03', 2), ('test_warning_05', 1), ('test_unknown_08', 3))]
        self.checks(3, *results)

    def test_counters(self):
        columns = ('Columns: num_services_ok num_services_warn num_services_crit '
                   'num_services_unknown worst_service_state worst_service_hard_state\n')
        self.assertEqual([[7, 1, 1, 1, 2, 2]],
                         self.rows('GET hosts\nFilter: name = test_host_005\n' + columns))
        self.assertEqual([[37, 1, 1, 1, 2, 2]],
                         self.rows('GET hostgroups\nFilter: name = hostgroup_01\n' + columns))
        self.assertEqual([[200, 197, 1, 1, 1]], self.rows(
            'GET services\nFilter: contacts >= test_contact\nStats: state != 9999\n'
            'Stats: state = 0\nStats: state = 1\nStats: state = 2\nStats: state = 3\n'))

    def test_limit_keeps_the_order(self):
        request = 'GET services\nColumns: host_name service_description state\n'
        rows = self.rows(request)
        self.assertEqual(200, len(rows))
        self.assertEqual(rows[:3], self.rows(request + 'Limit: 3\n'))
        self.assertEqual(
            [['test_host_005', 'test_critical_03', 2], ['test_host_005', 'test_unknown_08', 3]],
            sorted(row for row in self.rows(request + 'Filter: state != 0\n') if row[2] > 1))

    def test_group_members(self):
        (name, members), = self.rows('GET servicegroups\nColumns: name members\n'
                                     'Filter: name = servicegroup_01\n')
        self.assertEqual(40, len(members))
        self.assertIn(['test_host_000', 'test_ok_00'], members)
        # Each host is in "up" and in one of the five numbered groups
        rows = self.rows('GET hostsbygroup\nColumns: host_name hostgroup_name\n')
        self.assertEqual(20, len([row for row in rows if row[1] == 'up']))
        self.assertEqual(4, len([row for row in rows if row[1] == 'hostgroup_03']))

    def test_stats_by_hostgroup(self):
        rows = self.rows('GET servicesbyhostgroup\nFilter: host_groups >= up\n'
                         'Stats: has_been_checked = 0\nStats: state = 0\nStats: state = 2\n'
                         'Stats: acknowledged = 0\nStatsAnd: 2\nStatsGroupBy: hostgroup_name\n')
        self.assertEqual(['up', 0, 197, 1], [row for row in rows if row[0] == 'up'][0])


if __name__ == '__main__':
    unittest.main()
