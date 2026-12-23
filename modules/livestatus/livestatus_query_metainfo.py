#!/usr/bin/python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2012:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel@goebel-consult.de
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

import re
import time
from .counter import Counter
from .livestatus_stack import LiveStatusStack
from shinken.log import logger


# Stats: <aggregator> <column>
STATS_AGGREGATORS = ('sum', 'min', 'max', 'avg', 'std', 'suminv', 'avginv')


def has_not_more_than(list1, list2):
    return len(set(list1).difference(set(list2))) == 0

"""
There are several categories for queries. Their main difference is the kind
of event which invalidates the corresponding cache.

- CACHE_IMPOSSIBLE

- CACHE_PROGRAM_STATIC
applies to queries which ask for version numbers etc.

- CACHE_GLOBAL_STATS
applies to stats queries which ask for state only and don't refer to a specific host/service.
invalidated by a state change (check_result_brok)

- CACHE_GLOBAL_STATS_WITH_STATETYPE
the same, but takes hard/soft states into account.
invalidated by a state change
invalidated by a state_type change

- CACHE_GLOBAL_STATS_WITH_STATUS
applies to queries which ask for status (in_downtime/active/passive/...)
invalidated by changes in status update broks

- CACHE_HOST_STATS

- CACHE_SERVICE_STATS

- CACHE_IRREVERSIBLE_HISTORY
applies to queries which want to read log data from a time in the past.
If the columns are not of any type which can change later, this query
can be cached forever.

"""
CACHE_IMPOSSIBLE = 0
CACHE_PROGRAM_STATIC = 1
CACHE_GLOBAL_STATS = 2
CACHE_GLOBAL_STATS_WITH_STATETYPE = 3
CACHE_HOST_STATS = 4
CACHE_SERVICE_STATS = 5
CACHE_IRREVERSIBLE_HISTORY = 6

"""
Sometimes it is possible to see from the list of filters that this query's purpose
s to find one specific host or service (ot the services of one specific host).
The service is therefore tagged with a hint type, helping an upper layer to limit
the number of objects to process.
"""
HINT_NONE = 0
HINT_HOST = 1
HINT_HOSTS = 2
HINT_SERVICES_BY_HOST = 3
HINT_SERVICE = 4
HINT_SERVICES_BY_HOSTS = 5
HINT_SERVICES = 6
HINT_HOSTS_BY_GROUP = 7
HINT_SERVICES_BY_HOSTGROUP = 8
HINT_SERVICES_BY_GROUP = 9


class LiveStatusQueryMetainfoFilterStack(LiveStatusStack):
    """
    This is a filterstack which keeps the tree of the filters, made of
    ('Filter', attribute, operator, reference), ('Negate', filter),
    ('And', [filters]) and ('Or', [filters]).
    """

    def combine(self, kind, num):
        if num > 1:
            members = []
            for _ in range(min(num, self.qsize())):
                node = self.get_stack()
                # (a and b) and c = a and b and c
                members.extend(node[1] if node[0] == kind else [node])
            self.put_stack((kind, members))

    def not_elements(self):
        self.put_stack(('Negate', self.get_stack()))

    def and_elements(self, num):
        """Take num filters from the stack, and them and put the result back"""
        self.combine('And', num)

    def or_elements(self, num):
        """Take num filters from the stack, or them and put the result back"""
        self.combine('Or', num)

    def get_stack(self):
        """Return the top element from the stack or a filter which is always true"""
        if self.qsize() == 0:
            return ('And', [])
        else:
            return self.get()


class LiveStatusQueryMetainfo(object):
    """
    This class implements a more "machine-readable" form of a livestatus query.
    The lines of a query text are split up in a list of tuples,
    where the first element is the lql statement and the remaining elements
    are columns, attributes, operators etc.
    It's main purpose is to provide methods which are used to rank the query
    in specific categories.
    """

    def __init__(self, data):
        self.data = data
        self.cache_category = CACHE_IMPOSSIBLE
        self.query_hints = {
            'target': HINT_NONE,
        }
        self.table = 'TABLE_IS_NOT_SET'
        self.keyword_counter = Counter()
        self.metainfo_filter_stack = LiveStatusQueryMetainfoFilterStack()
        self.structure(data)
        self.key = hash(str(self.structured_data))
        self.is_stats = self.keyword_counter['Stats'] > 0
        self.client_localtime = int(time.time())
        self.stats_columns = [f[1] for f in self.structured_data if f[0] == 'Stats']
        self.filter_columns = [f[1] for f in self.structured_data if f[0] == 'Filter']
        self.columns = [x for f in self.structured_data if f[0] == 'Columns' for x in f[1]]
        self.categorize()
        self.choose_hint()

    def __str__(self):
        text = "table %s\n" % self.table
        text += "columns %s\n" % self.columns
        text += "stats_columns %s\n" % self.stats_columns
        text += "filter_columns %s\n" % list(set(self.filter_columns))
        text += "is_stats %s\n" % self.is_stats
        text += "is_cacheable %s\n" % str(self.cache_category != CACHE_IMPOSSIBLE)
        return text

    def structure(self, data):
        """
        Reformat the lines of a query so that they are a list of tuples
        where the first element is the keyword
        """
        self.structured_data = []
        for line in data.splitlines():
            line = line.strip()
            # Tools like NagVis send KEYWORK:option, and we prefer to have
            # a space following the:
            if ':' in line and not ' ' in line:
                line = line.replace(':', ': ')
            keyword = line.split(' ')[0].rstrip(':')
            if keyword == 'GET':
                self.table = self.split_command(line)[1]
                self.structured_data.append((keyword, self.split_command(line)[1]))
            elif keyword == 'Columns':  # Get the names of the desired columns
                _, columns = self.split_option_with_columns(line)
                self.structured_data.append((keyword, columns))
            elif keyword == 'ResponseHeader':
                _, responseheader = self.split_option(line)
                self.structured_data.append((keyword, responseheader))
            elif keyword == 'OutputFormat':
                _, outputformat = self.split_option(line)
                self.structured_data.append((keyword, outputformat))
            elif keyword == 'KeepAlive':
                _, keepalive = self.split_option(line)
                self.structured_data.append((keyword, keepalive))
            elif keyword == 'ColumnHeaders':
                _, columnheaders = self.split_option(line)
                self.structured_data.append((keyword, columnheaders))
            elif keyword == 'Limit':
                _, limit = self.split_option(line)
                self.structured_data.append((keyword, limit))
            elif keyword == 'AuthUser':
                _, authuser = self.split_option(line)
                self.structured_data.append((keyword, authuser))
                self.query_hints['authuser'] = authuser
            elif keyword == 'Filter':
                try:
                    _, attribute, operator, reference = re.split(r"[\s]+", line, 3)
                except Exception:
                    _, attribute, operator = re.split(r"[\s]+", line, 2)
                    reference = ''
                attribute = self.strip_table_from_column(attribute)
                self.metainfo_filter_stack.put_stack((keyword, attribute, operator, reference))
                self.structured_data.append((keyword, attribute, operator, reference))
            elif keyword == 'And':
                _, andnum = self.split_option(line)
                self.structured_data.append((keyword, andnum))
                self.metainfo_filter_stack.and_elements(andnum)
            elif keyword == 'Or':
                _, ornum = self.split_option(line)
                self.structured_data.append((keyword, ornum))
                self.metainfo_filter_stack.or_elements(ornum)
            elif keyword == 'Negate':
                self.structured_data.append((keyword,))
                self.metainfo_filter_stack.not_elements()
            elif keyword == 'StatsGroupBy':
                _, columns = self.split_option_with_columns(line)
                self.structured_data.append((keyword, columns))
            elif keyword == 'Stats':
                try:
                    _, attribute, operator, reference = self.split_option(line, 3)
                    if attribute in STATS_AGGREGATORS and reference.startswith('as '):
                        attribute, operator = operator, attribute
                    elif attribute in STATS_AGGREGATORS and reference == '=':
                        attribute, operator = operator, attribute
                        reference = ''
                except Exception:
                    _, attribute, operator = self.split_option(line, 3)
                    if attribute in STATS_AGGREGATORS:
                        attribute, operator = operator, attribute
                    reference = ''
                self.structured_data.append((keyword, attribute, operator, reference))
            elif keyword == 'StatsAnd':
                _, andnum = self.split_option(line)
                self.structured_data.append((keyword, andnum))
            elif keyword == 'StatsOr':
                _, ornum = self.split_option(line)
                self.structured_data.append((keyword, ornum))
            elif keyword == 'Separators':
                _, sep1, sep2, sep3, sep4 = line.split(' ', 5)
                self.structured_data.append((keyword, sep1, sep2, sep3, sep4))
            elif keyword == 'Localtime':
                _, self.client_localtime = self.split_option(line)
                # NO # self.structured_data.append((keyword, client_localtime))
            else:
                logger.warning("[Livestatus Query Metainfo] Received a line of input which i can't handle: '%s'" % line)
                self.structured_data.append((keyword, 'Received a line of input which i can\'t handle: %s' % line))
            self.keyword_counter[keyword] += 1
        self.metainfo_filter_stack.and_elements(self.metainfo_filter_stack.qsize())
        self.filter_tree = self.metainfo_filter_stack.get_stack()

    def split_command(self, line, splits=1):
        """Create a list from the words of a line"""
        return line.split(' ', splits)

    def split_option(self, line, splits=1):
        """Like split_commands, but converts numbers to int data type"""
        x = [(i.isdigit() and int(i)) or i for i in [token.strip() for token in re.split(r"[\s]+", line, splits)]]
        return x

    def split_option_with_columns(self, line):
        """Split a line in a command and a list of words"""
        cmd, columns = self.split_option(line)
        return cmd, [c for c in re.compile(r'\s+').split(columns)]

    def strip_table_from_column(self, column):
        """Cut off the table name, because it is possible
        to say service_state instead of state"""
        bygroupmatch = re.compile(r'(\w+)by.*group').search(self.table)
        if bygroupmatch:
            return re.sub(re.sub('s$', '', bygroupmatch.group(1)) + '_', '', column, 1)
        else:
            return re.sub(re.sub('s$', '', self.table) + '_', '', column, 1)

    def is_a_closed_chapter(self):
        """
        When the query is asking for log events from a time interval in the
        past, we can assume that the response will be a good candidate for
        caching. A precondition is, that only attributes are involved, which
        can not change over time. (ex. current_host_num_critical_services)
        """
        logline_elements = ['attempt', 'class', 'command_name', 'comment', 'contact_name', 'host_name', 'message', 'options', 'plugin_output', 'service_description', 'state', 'state_type', 'time', 'type']
        logline_elements.extend(['current_host_groups', 'current_service_groups'])
        if self.table == 'log':
            limits = sorted([(f[2], int(f[3])) for f in self.structured_data if f[0] == 'Filter' and f[1] == 'time'], key=lambda x: x[1])

            if len(limits) == 2 and limits[1][1] <= int(time.time()) and limits[0][0].startswith('>') and limits[1][0].startswith('<'):
                if has_not_more_than(self.columns, logline_elements):
                    return True
        return False

    def categorize(self):
        """
        Analyze the formalized query (which table, which columns, which
        filters, stats or not,...) and find a suitable cache_category.
        """
        # self.table, self.structured_data
        if self.table == 'status' and has_not_more_than(self.columns, ['livestatus_version', 'program_version', 'program_start']):
            self.cache_category = CACHE_PROGRAM_STATIC
        elif not self.keyword_counter['Filter'] and self.table == 'host' and has_not_more_than(self.columns, ['name', 'custom_variable_names', 'custom_variable_values', 'services']):
            self.cache_category = CACHE_GLOBAL_STATS
        elif self.table == 'log' and self.is_stats and has_not_more_than(self.stats_columns, ['state']):
            # and only 1 timefilter which is >=
            self.cache_category = CACHE_GLOBAL_STATS
        elif self.table == 'services' and self.is_stats and has_not_more_than(self.stats_columns, ['state']):
            # and only 1 timefilter which is >=
            self.cache_category = CACHE_GLOBAL_STATS
        elif self.is_a_closed_chapter():
            self.cache_category = CACHE_IRREVERSIBLE_HISTORY
        elif self.table == 'services' and not self.is_stats and has_not_more_than(self.columns, ['host_name', 'description', 'state', 'state_type']):
            self.cache_category = CACHE_SERVICE_STATS
        else:
            pass
            logger.debug("[Livestatus Query Metainfo] I cannot cache this %s" % str(self))

    def equal_values(self, node, attributes):
        """The values of these attributes, if this filter only sets them with =."""
        filters = node[1] if node[0] == 'And' else [node]
        values = {f[1]: f[3] for f in filters if f[0] == 'Filter' and f[2] == '='}
        if len(filters) == len(attributes) and set(values) == set(attributes):
            return tuple(values[attribute] for attribute in attributes)
        return None

    def possible_values(self, conditions, *attributes):
        """
        All the values that these attributes can have in the answer, thanks to
        one = or to several = in the same Or. An empty list if there is no limit.
        """
        for node in conditions:
            values = [self.equal_values(member, attributes)
                      for member in (node[1] if node[0] == 'Or' else [node])]
            if values and None not in values:
                return sorted(set(values))
        return []

    def choose_hint(self):
        """
        Find a filter which allows to look at a few objects only: the services
        of a host for example. It must be a condition for the whole request,
        that is a member of the top level And: a member of an Or, or something
        negated, does not limit the answer.
        """
        conditions = self.filter_tree[1] if self.filter_tree[0] == 'And' else [self.filter_tree]
        # What is contained in a list
        groups = {f[1]: f[3] for f in conditions if f[0] == 'Filter' and f[2] == '>='}
        hints = self.query_hints
        if self.table in ('hosts', 'hostsbygroup'):
            names = [name for name, in self.possible_values(conditions, 'name')]
            if len(names) == 1:
                # this helps: thruk_host_detail, thruk_host_status_detail,
                # thruk_service_detail, nagvis_host_icon
                hints.update(target=HINT_HOST, host_name=names[0])
            elif names:
                # this helps: nagvis host icons
                hints.update(target=HINT_HOSTS, host_name=names)
            elif 'groups' in groups:
                # this helps: nagvis hostgroup
                hints.update(target=HINT_HOSTS_BY_GROUP, hostgroup_name=groups['groups'])
        elif self.table in ('services', 'servicesbygroup', 'servicesbyhostgroup'):
            names = [name for name, in self.possible_values(conditions, 'host_name')]
            descriptions = self.possible_values(conditions, 'description')
            services = self.possible_values(conditions, 'host_name', 'description')
            if len(names) == 1 and len(descriptions) == 1:
                # this helps: multisite_service_detail, thruk_service_detail, nagvis_service_icon
                hints.update(target=HINT_SERVICE, host_name=names[0],
                             service_description=descriptions[0][0])
            elif len(names) == 1:
                # this helps: multisite_host_detail
                hints.update(target=HINT_SERVICES_BY_HOST, host_name=names[0])
            elif names:
                # this helps: nagvis host icons
                hints.update(target=HINT_SERVICES_BY_HOSTS, host_name=names)
            elif services:
                # Filter: host_name, Filter: service_description, And: 2, ... Or: n
                hints.update(target=HINT_SERVICES, host_names_service_descriptions=services)
            elif 'groups' in groups:
                # this helps: nagvis servicegroup
                hints.update(target=HINT_SERVICES_BY_GROUP, servicegroup_name=groups['groups'])
            elif 'host_groups' in groups:
                # this helps: nagvis hostgroup
                hints.update(target=HINT_SERVICES_BY_HOSTGROUP,
                             hostgroup_name=groups['host_groups'])
