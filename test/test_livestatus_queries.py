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


if __name__ == '__main__':
    unittest.main()
