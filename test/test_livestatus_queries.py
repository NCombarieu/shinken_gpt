#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Livestatus query language: each header, operator and output format."""

from shinken_modules import LivestatusTest
from shinken_test import unittest


class QueryTest(LivestatusTest):
    """The objects of the module are test_host_0, test_router_0 and test_ok_0."""

    def setUp(self):
        super(QueryTest, self).setUp()
        self.host = self.rg.hosts.find_by_name('test_host_0')
        self.router = self.rg.hosts.find_by_name('test_router_0')
        self.svc = self.rg.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')

    def names(self, request):
        """Flat list of the first column."""
        return [row[0] for row in self.rows(request)]


class TestStatsAggregators(QueryTest):

    AGGREGATORS = ('sum', 'min', 'max', 'avg', 'std', 'suminv', 'avginv')

    def stats(self, headers='', suffix=''):
        return self.rows('GET hosts\n%s%s' % (headers, ''.join(
            'Stats: %s latency%s\n' % (name, suffix) for name in self.AGGREGATORS)))

    def test_known_values(self):
        self.host.latency = 1.0
        self.router.latency = 4.0
        expected = [5, 1, 4, 2.5, 1.5, 1.25, 0.625]
        self.assertEqual([expected], self.stats())
        # The two other ways to write them
        self.assertEqual([expected], self.stats(suffix=' ='))
        self.assertEqual(expected, self.stats(suffix=' as x')[-1])
        self.assertEqual([['test_host_0', 1, 1, 1, 1, 0, 1, 1]],
                         self.stats('Filter: name = test_host_0\nColumns: name\n'))

    def test_null_value_has_no_inverse(self):
        self.host.latency = 0
        self.router.latency = 4.0
        self.assertEqual([[4, 0, 4, 2, 2, 0.25, 0.125]], self.stats())

    def test_no_object(self):
        self.assertEqual([[0] * 7], self.stats('Filter: name = nobody\n'))


class TestNumericNames(QueryTest):
    """A name can be made of digits: only the column says what is a number."""

    def setUp(self):
        super(TestNumericNames, self).setUp()
        self.host.host_name = self.host.alias = '1234'
        self.rg.contacts.find_by_name('test_contact').contact_name = '1234'
        self.rg.hosts.name_to_item['1234'] = self.host
        self.rg.before_publish()

    def test_filters(self):
        self.host.state_id = 1
        for expected, column, operator, value in (
                (['1234'], 'name', '=', '1234'), (['1234'], 'alias', '=', '1234'),
                (['1234'], 'alias', '=~', '1234'), (['test_router_0'], 'alias', '!=', '1234'),
                (['1234'], 'alias', '~', '^1234$'), (['test_router_0'], 'alias', '!~', '12'),
                (['1234'], 'alias', '=', '1234'), (['1234'], 'alias', '<', '2'),
                (['1234', 'test_router_0'], 'contacts', '>=', '1234'),
                (['1234'], 'state', '=', '1'), (['1234'], 'state', '>=', '0.5'),
                (['1234', 'test_router_0'], 'latency', '<', '10.5')):
            with self.subTest(column=column, operator=operator, value=value):
                self.assertEqual(expected, self.names(
                    'GET hosts\nColumns: name\nFilter: %s %s %s\n' % (column, operator, value)))

    def test_stats(self):
        self.assertEqual([[1, 1]], self.rows(
            'GET hosts\nStats: name = 1234\nStats: name != 1234\n'))

    def test_auth_user(self):
        self.assertEqual(['1234', 'test_router_0'],
                         self.names('GET hosts\nAuthUser: 1234\nColumns: name\n'))

    def test_wait_object(self):
        for condition in ('state = 0', 'alias = 1234'):
            output, _ = self.livestatus_broker.livestatus.handle_request(
                'GET hosts\nWaitObject: 1234\nWaitCondition: %s\nWaitTimeout: 1000\n'
                'Columns: name\n' % condition)
            self.assertEqual([self.host], list(output[0].launch_query()))
            self.assertEqual(1, output[0].wait_timeout)


class TestInvalidHeaders(QueryTest):
    """What we do not understand is an error: never more rows than wanted."""

    def test_errors(self):
        for table, header, text in (
                ('hosts', 'Filter: alias %% x', "invalid operator '%%'"),
                ('hosts', 'Filter: state = \u00b2', "invalid value '\u00b2' for column 'state'"),
                ('hosts', 'Filter: state = abc', "invalid value 'abc' for column 'state'"),
                ('hosts', 'Filter: state =', "invalid value '' for column 'state'"),
                ('hosts', 'Filter: name', 'invalid Filter header'),
                ('hosts', 'Filter:', 'invalid Filter header'),
                ('hosts', 'Stats: name', 'invalid Stats header'),
                ('hosts', 'Stats: state %% 1', "invalid operator '%%'"),
                ('hosts', 'And: x', 'invalid And header'),
                ('hosts', 'Or: \u00b2', 'invalid Or header'),
                ('hosts', 'Or: -1', 'invalid Or header'),
                ('hosts', 'StatsAnd: x', 'invalid StatsAnd header'),
                ('hosts', 'StatsOr:', 'invalid StatsOr header'),
                ('hosts', 'Limit: many', 'invalid Limit header'),
                ('log', 'Filter: time >= yesterday', "invalid value 'yesterday' for column 'time'"),
                ('hosts', 'WaitCondition: alias %% x', "invalid operator '%%'"),
                ('hosts', 'WaitCondition: state = 0\nWaitConditionAnd: x',
                 'invalid WaitConditionAnd header'),
                ('hosts', 'WaitObject: x\nWaitTimeout: long', 'invalid WaitTimeout header')):
            with self.subTest(header=header):
                self.assertEqual("Completely invalid GET request '%s'\n" % text,
                                 self.ask('GET %s\nColumns: name\n%s\n' % (table, header)))

    def test_strange_text_is_a_text(self):
        self.host.alias = '\u00b2'
        self.assertEqual(['test_host_0'],
                         self.names('GET hosts\nColumns: name\nFilter: alias = \u00b2\n'))


if __name__ == '__main__':
    unittest.main()
