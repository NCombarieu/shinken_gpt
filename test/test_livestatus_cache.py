#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Query cache of Livestatus (from test_livestatus_cache.py of mod-livestatus)."""

import shutil
import tempfile
import time

from shinken_modules import LivestatusTest, independent_checks, write_big_config
from shinken_test import time_hacker, unittest

from shinken.brok import Brok

STATS = ('GET services\nFilter: contacts >= test_contact\nStats: state != 9999\n'
         'Stats: state = 0\nStats: state = 1\nStats: state = 2\nStats: state = 3\n')


class CacheTest(LivestatusTest):

    query_cache = True

    def hits(self, request):
        """Answer, and whether it came from the cache."""
        launched = []
        query_cache = self.livestatus_broker.query_cache
        get_cached_query = query_cache.get_cached_query

        def spy(metainfo):
            result = get_cached_query(metainfo)
            launched.append(result[1])
            return result

        query_cache.get_cached_query = spy
        try:
            return self.ask(request), launched == [True]
        finally:
            del query_cache.get_cached_query


class TestStatsCache(CacheTest):

    def setUp(self):
        self.config = write_big_config(self.config_dir(), routers=1, hosts=8, services=10)
        super(TestStatsCache, self).setUp()

    def config_dir(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory)
        return directory

    def test_state_changes(self):
        self.all_up()
        one = ('GET services\nFilter: description = test_ok_00\nFilter: host_name = test_host_007\n'
               'Columns: host_name description state state_type\n')
        self.assertEqual(('test_host_007;test_ok_00;0;1\n', False), self.hits(one))
        self.assertEqual(('test_host_007;test_ok_00;0;1\n', True), self.hits(one))
        services = [self.find_service(host, name) for host, name in (
            ('test_host_005', 'test_ok_00'), ('test_host_005', 'test_ok_02'),
            ('test_host_005', 'test_ok_04'), ('test_host_007', 'test_ok_00'),
            ('test_host_007', 'test_ok_02'), ('test_host_007', 'test_ok_04'),
            ('test_host_001', 'test_ok_00'))]
        self.assertEqual(('80;80;0;0;0\n', False), self.hits(STATS))
        self.checks(1, *zip(services, (1, 1, 1, 3, 2, 2, 2), 'WWWUCCC'))
        self.assertEqual(('80;73;3;3;1\n', False), self.hits(STATS))
        self.assertEqual(('test_host_007;test_ok_00;3;0\n', False), self.hits(one))
        self.assertEqual(('test_host_007;test_ok_00;3;0\n', True), self.hits(one))
        self.checks(2, (services[3], 2, 'C'))
        self.assertEqual(('test_host_007;test_ok_00;2;1\n', False), self.hits(one))
        self.checks(2, (services[3], 0, 'O'))
        self.assertEqual(('test_host_007;test_ok_00;0;1\n', False), self.hits(one))
        self.assertEqual(('80;74;3;3;0\n', False), self.hits(STATS))
        self.assertEqual(('80;74;3;3;0\n', True), self.hits(STATS))


class TestLogHistory(CacheTest):
    """Alerts of several days, over the daily databases, cached or not."""

    DAYS = 3
    ROUNDS = 6

    def tearDown(self):
        time_hacker.set_my_time()
        super(TestLogHistory, self).tearDown()

    def send_log(self, when, line):
        brok = Brok('log', {'log': '[%d] %s\n' % (when, line)})
        self.livestatus_broker.manage_brok(brok)

    def test_a_long_history(self):
        independent_checks(self.find_service('test_host_0', 'test_ok_0'))
        now = time.time()
        midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        start, end = midnight - (self.DAYS - 1) * 86400, midnight
        expected = []
        for day in range(-self.DAYS, 0):
            for number in range(self.ROUNDS):
                when = int(midnight + day * 86400 + 60 + number * 86400 / self.ROUNDS)
                for offset, line in enumerate((
                        'SERVICE ALERT: test_host_0;test_ok_0;CRITICAL;SOFT;1;CRIT',
                        'SERVICE ALERT: test_host_0;test_ok_0;CRITICAL;SOFT;2;CRIT',
                        'SERVICE ALERT: test_host_0;test_ok_0;CRITICAL;HARD;3;CRIT',
                        'HOST ALERT: test_router_0;DOWN;HARD;3;DOWN',
                        'SERVICE NOTIFICATION: test_contact;test_host_0;test_ok_0;WARNING;notify;C',
                        'SERVICE ALERT: test_host_0;test_ok_0;OK;HARD;3;OK')):
                    self.send_log(when + offset, line)
                    if start <= when + offset <= end and line.startswith('SERVICE ALERT'):
                        expected.append([when + offset, line.split(';')[2]])
        self.assertEqual((self.DAYS - 1) * self.ROUNDS * 4, len(expected))
        store = self.livestatus_broker.db
        store.commit_and_rotate_log_db()
        request = (
            'GET log\nColumns: time options\nFilter: time >= %d\nFilter: time <= %d\n'
            'Filter: type = SERVICE ALERT\nAnd: 1\nFilter: type = HOST ALERT\nAnd: 1\n'
            'Filter: type = SERVICE FLAPPING ALERT\nFilter: type = HOST FLAPPING ALERT\n'
            'Filter: type = SERVICE DOWNTIME ALERT\nFilter: type = HOST DOWNTIME ALERT\n'
            'Filter: type ~ starting...\nFilter: type ~ shutting down...\nOr: 8\n'
            'Filter: host_name = test_host_0\nFilter: service_description = test_ok_0\nAnd: 5\n'
            % (start, end))

        def alerts():
            return [[when, options.split(';')[2]] for when, options in self.rows(request)]

        self.assertEqual(expected, alerts())
        self.assertEqual(expected, alerts())
        self.assertTrue(self.hits(request + 'OutputFormat: json\n')[1])
        # The same alerts when SQL does the work
        self.livestatus_broker.query_cache.wipeout()
        store.use_aggressive_sql = True
        self.assertEqual(expected, alerts())
        self.assertEqual(expected, alerts())


if __name__ == '__main__':
    unittest.main()
