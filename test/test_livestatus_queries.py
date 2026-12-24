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

import copy
import itertools
import json
import re
import sys
import time
import warnings
from unittest import mock

from shinken_modules import LivestatusTest
from shinken_test import unittest

from livestatus import livestatus_query
from shinken.comment import Comment
from shinken.objects.contact import Contact
from shinken.objects.host import Host
from shinken.objects.hostgroup import Hostgroup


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


class SlowRegex(object):
    """Stands for the package regex when it is not installed."""

    error = re.error

    def compile(self, pattern, flags=0):
        return self

    def search(self, text, timeout, concurrent):
        if timeout < 1:
            raise TimeoutError('regex timed out')
        return None


class TestAnswers(QueryTest):
    """Output formats, and errors in place of an answer, never in the middle of one."""

    def test_output_formats(self):
        request = 'GET hosts\nColumns: name state\nOutputFormat: '
        csv = 'test_host_0;0\ntest_router_0;0\n'
        for name in ('csv', 'CSV'):
            self.assertEqual(csv, self.ask(request + name))
        for name in ('json', 'JSON'):
            self.assertEqual([['test_host_0', 0], ['test_router_0', 0]],
                             json.loads(self.ask(request + name)))
        self.assertEqual(self.ask(request + 'python'), self.ask(request + 'Python'))
        self.assertEqual("Completely invalid GET request 'invalid OutputFormat 'xml', "
                         "use one of csv, json, python, wrapped_json'\n", self.ask(request + 'xml'))

    def test_wrapped_json(self):
        def answer(request):
            return json.loads(self.ask(request + 'OutputFormat: wrapped_json\n'))
        rows = [['test_host_0', 0], ['test_router_0', 0]]
        for headers, data, count in (
                ('', rows, 2), ('Limit: 1\n', rows[:1], 2), ('Filter: name = x\n', [], 0),
                ('Filter: name = test_router_0\nColumnHeaders: on\n', rows[1:], 1)):
            self.assertEqual({'data': data, 'total_count': count, 'columns': ['name', 'state']},
                             answer('GET hosts\nColumns: name state\n' + headers))
        self.assertEqual({'data': [[2]], 'total_count': 1, 'columns': ['0']},
                         answer('GET hosts\nStats: state = 0\n'))
        self.assertEqual({'data': [['test_host_0', 0]], 'total_count': 1,
                          'columns': ['host_name', 'total']}, answer(
            'GET services\nColumns: host_name\nStats: sum latency as total\n'))
        everything = answer('GET hosts\n')
        self.assertEqual(len(everything['columns']), len(everything['data'][0]))
        self.assertIn('address', everything['columns'])
        self.assertEqual(3, len(answer('GET log\n')))

    def test_errors(self):
        """Only the error, with its code when there is a header for it."""
        def broken(*args):
            raise RuntimeError('broken')
        for output_format in ('csv', 'json', 'python', 'wrapped_json'):
            for table, header, code, text in (
                    ('hosts', 'Filter: x = 1', 450, "Invalid GET request, no such column 'x'\n"),
                    ('contacts', 'Filter: x = 1', 450, "Invalid GET request, no such column 'x'\n"),
                    ('hosts', 'Stats: x = 1', 450, "Invalid GET request, no such column 'x'\n"),
                    ('hosts', 'Stats: sum x', 450, "Invalid GET request, no such column 'x'\n"),
                    ('hosts', 'StatsGroupBy: x\nStats: state = 0', 450,
                     "Invalid GET request, no such column 'x'\n"),
                    ('nothing', '', 404, "Invalid GET request, no such table 'nothing'\n"),
                    ('hosts', 'Stats: sum name', 452,
                     "Completely invalid GET request 'the column 'name' is not a number'\n"),
                    ('hosts', 'Filter: alias = x', 500,
                     "Internal server error: RuntimeError('broken')\n"),
                    ('hosts', 'Stats: state = 0', 500,
                     "Internal server error: RuntimeError('broken')\n"),
                    ('log', '', 500, "Internal server error: RuntimeError('broken')\n")):
                request = 'GET %s\n%s\nOutputFormat: %s\n' % (table, header, output_format)
                with self.subTest(request=request), \
                        mock.patch.object(self.rg.hosts, '__itersorted__', broken), \
                        mock.patch.object(self.livestatus_broker.livestatus.db,
                                          'get_live_data_log', broken):
                    self.assertEqual(text, self.ask(request))
                    self.assertEqual('%d %11d\n%s' % (code, len(text), text),
                                     self.ask(request + 'ResponseHeader: fixed16\n'))

    def test_order_of_the_headers(self):
        headers = ['Columns: name', 'ColumnHeaders: on', 'Filter: name = test_host_0']
        for permutation in itertools.permutations(headers):
            self.assertEqual('name\ntest_host_0\n',
                             self.ask('GET hosts\n%s\n' % '\n'.join(permutation)))

    def test_name_of_the_table_in_a_column(self):
        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            for table in ('hosts', 'hostsbygroup'):
                self.assertIn('test_host_0', self.names(
                    'GET %s\nColumns: host_name\nFilter: host_state = 0\n' % table))

    def test_separators(self):
        self.assertEqual('test_host_0,0|test_router_0,0\n', self.ask(
            'GET hosts\nColumns: name state\nSeparators: 124 44 59 47\n'))
        invalid = ['10', '10 59 44 124 1', 'a b c d', '10 59 44 -1', '']
        if sys.version_info >= (3, 13):
            invalid.append('10 10 44 124')  # the csv module does not accept it any more
        for value in invalid:
            self.assertEqual("Completely invalid GET request 'invalid Separators header'\n",
                             self.ask('GET hosts\nSeparators: %s\n' % value))

    def test_stats_negate(self):
        self.assertEqual([[1, 1, 2, 0]], self.rows(
            'GET hosts\nStats: name = test_host_0\nStats: name = test_host_0\nStatsNegate:\n'
            'Stats: name = test_host_0\nStats: state = 1\nStatsAnd: 2\nStatsNegate:\n'
            'Stats: state = 1\n'))
        for header in ('StatsNegate:', 'Negate:'):
            self.assertEqual("Completely invalid GET request "
                             "'cannot combine 1 filters, there are only 0'\n",
                             self.ask('GET hosts\n%s\n' % header))

    def test_stats_by_list(self):
        """A list can be a group too."""
        self.assertEqual([[['test_router_0'], 1], [[], 1]], self.rows(
            'GET hosts\nColumns: parents\nStats: state = 0\n'))

    def test_unknown_header(self):
        livestatus_query.LiveStatusQuery.unknown_headers.clear()
        with mock.patch.object(livestatus_query.logger, 'warning') as warning:
            for _ in range(3):
                self.assertEqual(2, len(self.names('GET hosts\nColumns: name\nSort: name asc\n')))
        self.assertEqual(1, warning.call_count)
        self.assertEqual('Sort: name asc', warning.call_args[0][1])


class TestListOperators(QueryTest):
    """The operators of a list are about what it contains."""

    LISTS = ([], ['One'], ['One', 'two', 'three'])

    def matching(self, table, column, condition):
        """Which ones of the three objects of setUp are in the answer."""
        names = self.names('GET %s\nColumns: display_name\nFilter: %s %s\n'
                           % (table, column, condition))
        return ''.join(sorted(names))

    def setUp(self):
        super(TestListOperators, self).setUp()
        for items, item in ((self.rg.hosts, self.host), (self.rg.services, self.svc)):
            items.items.clear()
            for i, names in enumerate(self.LISTS):
                new = items.items[i] = copy.copy(item)
                new.id = i
                new.display_name = str(i)
                if item is self.host:
                    new.host_name = str(i)
                    new.hostgroups = [Hostgroup({'hostgroup_name': name}) for name in names]
                    new.parents = [Host({'host_name': name}) for name in names]
                    new.comments = [Comment(new, 0, 'admin', name, 1, 1, 0, False, 0)
                                    for name in names]
                    for number, comment in enumerate(new.comments):
                        comment.id = number + 1
                else:
                    new.service_description = str(i)
                    new.contacts = [Contact({'contact_name': name}) for name in names]
        self.rg.before_publish()

    def test_operators(self):
        for expected, condition in (
                ('0', '='), ('12', '!='), ('0', '=~'), ('12', '!=~'),
                ('', '= One'), ('012', '!= One'),
                ('12', '>= One'), ('2', '>= two'), ('', '>= one'), ('', '>= On'),
                ('0', '!>= One'), ('01', '!>= two'),
                ('0', '< One'), ('01', '< two'), ('012', '< one'),
                ('12', '!< One'), ('2', '!< two'),
                ('12', '<= oNE'), ('', '<= on'), ('0', '!<= oNE'),
                ('0', '> oNE'), ('01', '> TWO'), ('12', '!> oNE'),
                ('12', '~ ^O'), ('2', '~ ^t.*e$'), ('', '~ ^o'), ('0', '!~ ^O'),
                ('01', '!~ ^t'), ('12', '~~ ^o'), ('2', '~~ ^TH'), ('0', '!~~ ^o')):
            for table, column in (('hosts', 'groups'), ('hosts', 'parents'),
                                  ('services', 'contacts')):
                with self.subTest(column=column, condition=condition):
                    self.assertEqual(expected, self.matching(table, column, condition))

    def test_elements_which_are_not_texts(self):
        for expected, condition in (('12', 'comments >= 1'), ('2', 'comments >= 3'),
                                    ('01', 'comments < 2'), ('0', 'comments ='),
                                    ('0', 'comments_with_info ='), ('12', 'comments_with_info !='),
                                    ('2', 'comments_with_info ~ admin.*two'),
                                    ('12', 'comments_with_info >= 1|admin|One')):
            for output_format in ('csv', 'json'):
                with self.subTest(condition=condition, output_format=output_format):
                    answer = self.ask('GET hosts\nColumns: name\nFilter: %s\nOutputFormat: %s\n'
                                      % (condition, output_format))
                    self.assertEqual(expected, ''.join(re.findall('[012]', answer)))

    def test_negation_of_any_operator(self):
        self.rg.hosts[1].alias = 'One'
        self.rg.hosts[2].alias = None
        for column, value in (('name', '1'), ('alias', 'one'), ('state', '0'), ('latency', '0.5'),
                              ('groups', 'one'), ('acknowledged', '0')):
            for operator in ('=', '=~', '~', '~~', '<', '>', '<=', '>='):
                with self.subTest(column=column, operator=operator):
                    matching = self.matching('hosts', column, '%s %s' % (operator, value))
                    others = self.matching('hosts', column, '!%s %s' % (operator, value))
                    self.assertEqual('012', ''.join(sorted(matching + others)))

    def test_unknown_column(self):
        # Without waiting for an object to compare
        for header in ('Filter: serialnumber = 1', 'Filter: columns = 1', 'Stats: other = 1',
                       'WaitCondition: other = 1'):
            for table in ('hosts', 'pollers'):
                self.assertEqual("Invalid GET request, no such column '%s'\n" % header.split()[1],
                                 self.ask('GET %s\nColumns: name\n%s\n' % (table, header)))


class TestCostOfFilters(QueryTest):
    """A request cannot block the module, wanted or not."""

    def error(self, header, table='hosts'):
        # Our own time: a busy machine is not a slow request
        start = time.process_time()
        answer = self.ask('GET %s\nColumns: name\nResponseHeader: fixed16\n%s\n' % (table, header))
        self.assertLess(time.process_time() - start, 1)
        self.assertRegex(answer, "^452 +[0-9]+\nCompletely invalid GET request '.*'\n$")
        return answer.split("Completely invalid GET request '")[1][:-2]

    def test_number_of_filters(self):
        two = 'Filter: state = 0\nFilter: state = 1\n'
        for table in ('hosts', 'log'):
            self.assertEqual('cannot combine 20000000 filters, there are only 0',
                             self.error('And: 20000000', table))
            self.assertEqual('cannot combine 3 filters, there are only 2',
                             self.error(two + 'Or: 3', table))
            self.assertEqual('cannot combine 2 filters, there are only 1',
                             self.error(two + 'Or: 2\nAnd: 2', table))
        self.assertEqual('cannot combine 3 filters, there are only 2',
                         self.error(two.replace('Filter', 'Stats') + 'StatsAnd: 3'))
        self.assertEqual('cannot combine 3 filters, there are only 0', self.error('StatsOr: 3'))
        self.assertEqual('cannot combine 3 filters, there are only 2',
                         self.error(two.replace('Filter', 'WaitCondition') + 'WaitConditionOr: 3'))
        # No effect, as before
        for header in ('And: 0', 'And: 1', 'Or: 1'):
            self.assertEqual(['test_host_0'], self.names(
                'GET hosts\nColumns: name\nFilter: name = test_host_0\n%s\n' % header))

    def test_invalid_regex(self):
        for pattern in ('[', '(', '*', 'a{99999999999}', '(' * 1000 + ')' * 1000):
            for operator in ('~', '~~', '!~', '!~~'):
                self.assertTrue(self.error('Filter: name %s %s' % (operator, pattern)).startswith(
                    "invalid regex '%s': " % pattern))

    def test_length_of_a_regex(self):
        self.assertEqual('a regex cannot be longer than 2048 characters',
                         self.error('Filter: name ~ ' + 'x' * 2049))
        # The search field of an interface can give a long list of names
        self.assertEqual(['test_host_0'], self.names(
            'GET hosts\nColumns: name\nFilter: name ~~ ^(%s|TEST_HOST_0)$\n' % ('x' * 2030)))

    def test_time_of_a_regex(self):
        self.host.output = 'a' * 60 + '!'
        engine = livestatus_query.regex or SlowRegex()
        with mock.patch.object(livestatus_query, 'regex', engine), \
                mock.patch.object(livestatus_query.LiveStatusQuery, 'regex_timeout', 0.3):
            self.assertEqual("the regex '(a|aa)+$' takes too much time",
                             self.error('Filter: plugin_output ~ (a|aa)+$'))


if __name__ == '__main__':
    unittest.main()
