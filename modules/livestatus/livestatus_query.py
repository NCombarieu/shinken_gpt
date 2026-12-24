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

import os
import re
import csv
import time
import copy
import traceback
from io import StringIO
from itertools import chain, islice
from statistics import pstdev

try:
    # This optional package can stop a search which takes too long, and lets
    # the other threads work meanwhile. The standard module cannot.
    import regex
except ImportError:
    regex = None

from shinken.log import logger
from .mapping import (
    table_class_map, find_filter_converter, list_livestatus_attributes, Problem, Column)
from .livestatus_response import LiveStatusResponse
from .livestatus_stack import LiveStatusStack
from .livestatus_lines import split_lines
from .livestatus_constraints import LiveStatusConstraints
from .livestatus_query_metainfo import LiveStatusQueryMetainfo, STATS_AGGREGATORS
from .livestatus_response import Separators
from .livestatus_query_error import LiveStatusQueryError

class LiveStatusQuery(object):

    my_type = 'query'

    # Every operator, alone or after a "!"
    filter_operators = ('=', '>', '>=', '<', '<=', '=~', '~', '~~',
                        '!=', '!>', '!>=', '!<', '!<=', '!=~', '!~', '!~~')

    output_formats = ('csv', 'json', 'python', 'wrapped_json')

    # The headers which were ignored, to tell it only once
    unknown_headers = set()

    # The columns which had no value for an object, to tell it only once
    failed_columns = set()

    # Seconds that a request can spend in regular expressions
    regex_timeout = 10

    def __init__(self, datamgr, query_cache, db, pnp_path, return_queue, counters):
        # Runtime data form the global LiveStatus object
        self.datamgr = datamgr
        self.query_cache = query_cache
        self.db = db
        self.pnp_path = pnp_path
        self.return_queue = return_queue
        self.counters = counters

        # Private attributes for this specific request
        self.response = LiveStatusResponse()
        self.authuser = None
        self.table = None
        self.columns = []
        self.filtercolumns = []
        self.prefiltercolumns = []
        self.outputcolumns = []
        self.stats_group_by = []
        self.stats_columns = []
        self.aliases = []
        self.limit = None
        self.total_count = 0  # without the limit, for wrapped_json only
        self.extcmd = False

        # Initialize the stacks which are needed for the Filter: and Stats:
        # filter- and count-operations
        self.filter_stack = LiveStatusStack()
        self.stats_filter_stack = LiveStatusStack()
        self.stats_postprocess_stack = LiveStatusStack()
        self.stats_query = False
        self.regex_time_left = self.regex_timeout

        # When was this query launched?
        self.tic = time.time()
        # Clients can also send their local time with the request
        self.client_localtime = self.tic

        # This is mostly used in the Response.format... which needs to know
        # the class behind a queries table
        self.table_class_map = table_class_map

    def __str__(self):
        output = "LiveStatusRequest:\n"
        for attr in ["table", "columns", "filtercolumns", "prefiltercolumns", "aliases", "stats_group_by", "stats_query"]:
            output += "request %s: %s\n" % (attr, getattr(self, attr))
        return output

    def invalid(self, text):
        """The error to raise for a header that we cannot understand"""
        return LiveStatusQueryError(452, text)

    def split_command(self, line, splits=1):
        """Create a list from the words of a line"""
        return line.split(' ', splits)

    def split_option(self, line, splits=1):
        """
        Like split_command, for any kind of space. The arguments are strings:
        whether 1234 is a number or a name depends on the column.
        """
        tokens = re.split(r"\s+", line, maxsplit=splits)
        if len(tokens) < 2:
            raise self.invalid('invalid %s header' % line.rstrip(':'))
        return tokens

    def split_count(self, line):
        """The number of a header like Limit, And or Or"""
        keyword, number = self.split_option(line)
        if not (number.isascii() and number.isdigit()):
            raise self.invalid('invalid %s header' % keyword.rstrip(':'))
        return int(number)

    def split_option_with_columns(self, line):
        """Split a line in a command and a list of words"""
        cmd, columns = self.split_option(line)
        return cmd, [self.strip_table_from_column(c) for c in re.compile(r'\s+').split(columns)]

    def strip_table_from_column(self, column):
        """Cut off the table name, because it is possible
        to say service_state instead of state"""
        bygroupmatch = re.compile(r'(\w+)by.*group').search(self.table)
        name = bygroupmatch.group(1) if bygroupmatch else self.table
        # Only at the beginning: a service has a host_worst_service_state
        return column.removeprefix(name.removesuffix('s') + '_')

    def parse_input(self, data):
        """Parse the lines of a livestatus request.

        This function looks for keywords in input lines and
        sets the attributes of the request object

        """
        for line in split_lines(data):
            line = line.strip()
            # Tools like NagVis send KEYWORK:option, and we prefer to have
            # a space following the:
            if ':' in line and not ' ' in line:
                line = line.replace(':', ': ')
            keyword = line.split(' ')[0].rstrip(':')
            if keyword == 'GET':  # Get the name of the base table
                _, self.table = self.split_command(line)
                if self.table not in list(table_class_map.keys()):
                    raise LiveStatusQueryError(404, self.table)
                if self.table == 'log':
                    # Drop SQL filters a previous (e.g. cached or failed)
                    # query on this connection may have left behind.
                    reset_filters = getattr(self.db, 'reset_filters', None)
                    if callable(reset_filters):
                        reset_filters()
            elif keyword == 'Columns':  # Get the names of the desired columns
                _, self.columns = self.split_option_with_columns(line)
            elif keyword == 'ResponseHeader':
                _, responseheader = self.split_option(line)
                self.response.responseheader = responseheader
            elif keyword == 'OutputFormat':
                _, outputformat = self.split_option(line)
                outputformat = outputformat.lower()
                if outputformat not in self.output_formats:
                    raise self.invalid("invalid OutputFormat '%s', use one of %s"
                                       % (outputformat, ', '.join(self.output_formats)))
                self.response.wrapped_json = outputformat == 'wrapped_json'
                self.response.outputformat = outputformat.replace('wrapped_', '')
            elif keyword == 'KeepAlive':
                _, keepalive = self.split_option(line)
                self.response.keepalive = keepalive
            elif keyword == 'ColumnHeaders':
                _, columnheaders = self.split_option(line)
                self.response.columnheaders = columnheaders
            elif keyword == 'Limit':
                self.limit = self.split_count(line)
            elif keyword == 'AuthUser':
                _, self.authuser = self.split_option(line)
            elif keyword == 'Filter':
                try:
                    _, attribute, operator, reference = self.split_option(line, 3)
                except ValueError as err:
                    try:
                        _, attribute, operator, reference = self.split_option(line, 2) + ['']
                    except ValueError as err:
                        raise self.invalid('invalid Filter header')
                if operator in self.filter_operators:
                    # Cut off the table name
                    attribute = self.strip_table_from_column(attribute)
                    # Some operators can simply be negated
                    if operator in ['!>', '!>=', '!<', '!<=']:
                        operator = {'!>': '<=', '!>=': '<', '!<': '>=', '!<=': '>'}[operator]
                    # Put a function on top of the filter_stack which implements
                    # the desired operation
                    self.filtercolumns.append(attribute)
                    self.prefiltercolumns.append(attribute)
                    self.filter_stack.put_stack(self.make_filter(operator, attribute, reference))
                    if self.table == 'log':
                        self.db.add_filter(operator, attribute, reference)
                else:
                    raise self.invalid("invalid operator '%s'" % operator)
            elif keyword == 'And':
                andnum = self.split_count(line)
                # Take the last andnum functions from the stack
                # Construct a new function which makes a logical and
                # Put the function back onto the stack
                self.filter_stack.and_elements(andnum)
                if self.table == 'log':
                    self.db.add_filter_and(andnum)
            elif keyword == 'Or':
                ornum = self.split_count(line)
                # Take the last ornum functions from the stack
                # Construct a new function which makes a logical or
                # Put the function back onto the stack
                self.filter_stack.or_elements(ornum)
                if self.table == 'log':
                    self.db.add_filter_or(ornum)
            elif keyword == 'Negate':
                self.filter_stack.not_elements()
                if self.table == 'log':
                    self.db.add_filter_not()
            elif keyword == 'StatsGroupBy':
                _, stats_group_by = self.split_option_with_columns(line)
                self.filtercolumns.extend(stats_group_by)
                self.stats_group_by.extend(stats_group_by)
                # Deprecated. If your query contains at least one Stats:-header
                # then Columns: has the meaning of the old StatsGroupBy: header
            elif keyword == 'Stats':
                self.stats_query = True
                try:
                    _, attribute, operator, reference = self.split_option(line, 3)
                    if attribute in STATS_AGGREGATORS and reference.startswith('as '):
                        attribute, operator = operator, attribute
                        _, alias = reference.split(' ')
                        self.aliases.append(alias)
                    elif attribute in STATS_AGGREGATORS and reference == '=':
                        # Workaround for thruk-cmds like: Stats: sum latency =
                        attribute, operator = operator, attribute
                        reference = ''
                except ValueError:
                    try:
                        _, attribute, operator = self.split_option(line, 3)
                    except ValueError:
                        raise self.invalid('invalid Stats header')
                    if attribute in STATS_AGGREGATORS:
                        attribute, operator = operator, attribute
                    reference = ''
                attribute = self.strip_table_from_column(attribute)
                if operator in self.filter_operators:
                    if operator in ['!>', '!>=', '!<', '!<=']:
                        operator = {'!>': '<=', '!>=': '<', '!<': '>=', '!<=': '>'}[operator]
                    self.filtercolumns.append(attribute)
                    self.stats_columns.append(attribute)
                    self.stats_filter_stack.put_stack(
                        self.make_filter(operator, attribute, reference))
                    self.stats_postprocess_stack.put_stack(len)
                elif operator in STATS_AGGREGATORS:
                    self.stats_columns.append(attribute)
                    self.stats_filter_stack.put_stack(lambda item: True)
                    self.stats_postprocess_stack.put_stack(
                        self.make_aggregator(operator, attribute))
                else:
                    raise self.invalid("invalid operator '%s'" % operator)
            elif keyword == 'StatsAnd':
                andnum = self.split_count(line)
                self.stats_filter_stack.and_elements(andnum)
            elif keyword == 'StatsOr':
                ornum = self.split_count(line)
                self.stats_filter_stack.or_elements(ornum)
            elif keyword == 'StatsNegate':
                self.stats_filter_stack.not_elements()
            elif keyword == 'Separators':
                try:
                    separators = Separators(*[chr(int(sep)) for sep in line.split()[1:]])
                    # The field separator cannot be any character
                    csv.writer(StringIO(), delimiter=separators.field)
                except (TypeError, ValueError, OverflowError):
                    raise self.invalid('invalid Separators header')
                self.response.separators = separators
            elif keyword == 'Localtime':
                _, self.client_localtime = self.split_option(line)
            elif keyword == 'COMMAND':
                _, self.extcmd = line.split(' ', 1)
            else:
                # This line is not valid or not implemented
                if keyword not in self.unknown_headers and len(self.unknown_headers) < 100:
                    self.unknown_headers.add(keyword)
                    logger.warning("[Livestatus Query] Unknown header, it is ignored: '%s'", line)
        if self.authuser is None and self.datamgr.rg.require_authuser:
            raise LiveStatusQueryError(403, 'the AuthUser header is required')
        self.metainfo = LiveStatusQueryMetainfo(data)

    def process_query(self):
        try:
            result = self.launch_query()
            self.response.format_live_data(result, self.columns, self.aliases)
            return self.response.respond()
        except LiveStatusQueryError:
            raise
        except Exception as err:
            logger.error("[Livestatus Query] Unexpected error: %s", traceback.format_exc())
            raise LiveStatusQueryError(500, err)

    def launch_query(self):
        """ Prepare the request object's filter stacks """

        # The Response object needs to access the Query
        self.response.load(self)

        # A minimal integrity check
        if not self.table:
            return []

        # Ask the cache if this request was already answered under the same
        # circumstances. (And f not, whether this query is cacheable at all)
        cacheable, cache_hit, cached_response = self.query_cache.get_cached_query(self.metainfo)
        if cache_hit:
            self.columns = cached_response['columns']
            self.response.columnheaders = cached_response['columnheaders']
            self.total_count = cached_response['total_count']
            return cached_response['result']

        # Make columns unique
        self.filtercolumns = list(set(self.filtercolumns))
        self.prefiltercolumns = list(set(self.prefiltercolumns))
        self.stats_columns = list(set(self.stats_columns))

        if self.stats_query:
            if len(self.columns) > 0:
                # StatsGroupBy is deprecated. Columns: can be used instead
                self.stats_group_by = self.columns
            elif len(self.stats_group_by) > 0:
                self.columns = self.stats_group_by + self.stats_columns
            self.group_columns = [self.get_column(name) for name in self.stats_group_by]
            #if len(self.stats_columns) > 0 and len(self.columns) == 0:
            if len(self.stats_columns) > 0:
                self.columns = self.stats_columns + self.columns
        else:
            if len(self.columns) == 0:
                self.outputcolumns = list_livestatus_attributes(self.table)
            else:
                self.outputcolumns = self.columns

        # Make one big filter where the single filters are anded
        self.filter_stack.and_elements(self.filter_stack.qsize())

        # Get the function which implements the Filter: statements
        filter_func = self.filter_stack.get_stack()
        without_filter = len(self.filtercolumns) == 0
        cs = LiveStatusConstraints(filter_func, without_filter, self.authuser)

        # Remember the number of stats filters. We need these numbers as columns later.
        # But we need to ask now, because get_live_data() will empty the stack
        num_stats_filters = self.stats_filter_stack.qsize()
        if self.table == 'log':
            result = self.get_live_data_log(cs)
        else:
            # If the pnpgraph_present column is involved, then check
            # with each request if the pnp perfdata path exists
            self.pnp_path_readable = bool(
                'pnpgraph_present' in self.columns + self.filtercolumns + self.prefiltercolumns
                and self.pnp_path and os.access(self.pnp_path, os.R_OK))
            # Apply the filters on the broker's host/service/etc elements. Now, because
            # an error must come before the beginning of the answer.
            result = list(self.get_live_data(cs))

        if self.stats_query:
            self.columns = list(range(num_stats_filters))
            if self.stats_group_by:
                self.columns = tuple(list(self.stats_group_by) + list(self.columns))
            if len(self.aliases) == 0:
                # If there were Stats: statements without "as", show no column headers at all
                self.response.columnheaders = 'off'
            else:
                self.response.columnheaders = 'on'
            # statsify_result returns a dict with column numbers as keys
            result = self.statsify_result(result)
            self.total_count = len(result)

        if cacheable and not cache_hit:
            # We cannot cache generators, so we must first read them into a list
            rows = iter(result)
            result = list(islice(rows, self.query_cache.max_rows + 1))
            if len(result) > self.query_cache.max_rows:
                return chain(result, rows)
            # Especially for stats requests also the columns and headers
            # are modified, so we need to save them too.
            self.query_cache.cache_query(self.metainfo, {
                'result': result,
                'columns': self.columns,
                'columnheaders': self.response.columnheaders,
                'total_count': self.total_count,
            })

        return result

    # What each table contains, before the Filter and Limit headers

    def get_objects(self):
        return list(getattr(self.datamgr.rg, self.table))

    def get_sorted_objects(self):
        # Depending on the hints in the query's metainfo, the list can be only a subset.
        return getattr(self.datamgr.rg, self.table).__itersorted__(self.metainfo.query_hints)

    def get_comments_or_downtimes(self):
        """Those of the services and hosts which the AuthUser can see"""
        hints = self.metainfo.query_hints
        return (item for objs in (self.datamgr.rg.services, self.datamgr.rg.hosts)
                for obj in objs.__itersorted__(hints)
                for item in getattr(obj, self.table))

    def get_members(self, objs, get_groups, attribute):
        """
        For each group of each host or service, a copy of this host or service
        with the group in this new attribute. They are sorted by group.
        """
        members = []
        for obj in objs.__itersorted__(self.metainfo.query_hints):
            for group in get_groups(obj):
                member = copy.copy(obj)
                setattr(member, attribute, group)
                members.append(member)
        return sorted(members, key=lambda member: getattr(member, attribute).get_name())

    def get_hosts_by_group(self):
        return self.get_members(self.datamgr.rg.hosts, lambda h: h.hostgroups, 'hostgroup')

    def get_services_by_group(self):
        return self.get_members(
            self.datamgr.rg.services, lambda s: s.servicegroups, 'servicegroup')

    def get_services_by_hostgroup(self):
        return self.get_members(
            self.datamgr.rg.services, lambda s: s.host.hostgroups, 'hostgroup')

    def get_problems(self):
        hints = self.metainfo.query_hints
        return (Problem(obj, obj.impacts)
                for objs in (self.datamgr.rg.hosts, self.datamgr.rg.services)
                for obj in objs.__itersorted__(hints) if obj.is_problem)

    def get_status(self):
        return list(self.datamgr.rg.configs.values())

    def get_columns(self):
        tables = ['columns', 'hosts', 'services', 'hostgroups', 'servicegroups', 'contacts',
                  'contactgroups', 'commands', 'downtimes', 'comments', 'timeperiods', 'status',
                  'log', 'hostsbygroup', 'servicesbygroup', 'servicesbyhostgroup']
        for table in tables:
            cls = self.table_class_map[table][1]
            for name in cls.lsm_columns:
                yield Column(table, name, getattr(cls, 'lsm_' + name))

    objects_getters = {
        'hosts':                get_sorted_objects,
        'services':             get_sorted_objects,
        'commands':             get_sorted_objects,
        'schedulers':           get_objects,
        'brokers':              get_objects,
        'pollers':              get_objects,
        'reactionners':         get_objects,
        'contacts':             get_sorted_objects,
        'contactgroups':        get_sorted_objects,
        'hostgroups':           get_sorted_objects,
        'servicegroups':        get_sorted_objects,
        'timeperiods':          get_sorted_objects,
        'downtimes':            get_comments_or_downtimes,
        'comments':             get_comments_or_downtimes,
        'hostsbygroup':         get_hosts_by_group,
        'servicesbygroup':      get_services_by_group,
        'problems':             get_problems,
        'status':               get_status,
        'columns':              get_columns,
        'servicesbyhostgroup':  get_services_by_hostgroup,
    }

    def select(self, items, cs):
        """Apply the Filter and Limit headers to the objects of any table"""
        if not cs.without_filter:
            items = filter(cs.filter_func, items)
        if self.response.wrapped_json and not self.stats_query:
            items = list(items)
            self.total_count = len(items)
        # The limit is for the lines of the answer, not for what the Stats count
        if self.limit is not None and not self.stats_query:
            items = islice(items, self.limit)
        return items

    def get_filtered_objects(self, cs):
        return self.select(self.objects_getters[self.table](self), cs)

    # The function to call for each table
    objects_get_handlers = dict.fromkeys(objects_getters, get_filtered_objects)

    def get_live_data(self, cs):
        """Find the objects which match the request.

        This function scans a list of objects (hosts, services, etc.) and
        applies the filter functions first. The remaining objects are
        converted to simple dicts which have only the keys that were
        requested through Column: attributes. """
        # We will use prefiltercolumns here for some serious speedup.
        # For example, if nagvis wants Filter: host_groups >= hgxy
        # we don't have to use the while list of hostgroups in
        # the innermost loop
        # Filter: host_groups >= linux-servers
        # host_groups is a service attribute
        # We can get all services of all hosts of all hostgroups and filter at the end
        # But it would save a lot of time to already filter the hostgroups. This means host_groups must be hard-coded
        # Also host_name, but then we must filter the second step.
        # And a mixture host_groups/host_name with FilterAnd/Or? Must have several filter functions

        handler = self.objects_get_handlers.get(self.table, None)
        if not handler:
            logger.warning("[Livestatus Query] Got unhandled table: %s" % (self.table))
            return []

        # The full objects (Host, Service, ....)
        return handler(self, cs)

    def visible_log_lines(self, lines):
        """The lines about the hosts and services of the AuthUser, or about himself"""
        hints = self.metainfo.query_hints
        hosts = {h.host_name for h in self.datamgr.rg.hosts.__itersorted__(hints)}
        services = {(s.host_name, s.service_description)
                    for s in self.datamgr.rg.services.__itersorted__(hints)}
        for line in lines:
            if (line.contact_name == self.authuser
                    or (line.host_name, line.service_description) in services
                    or (not line.service_description and line.host_name in hosts)):
                yield line

    def get_live_data_log(self, cs):
        '''
        :param cs: The `LiveStatusConstraints´ instance to use for the live data logs.
        :return: a generator which yields logs matching the given "cs" constraints.
        '''
        lines = self.db.get_live_data_log()
        if self.authuser is not None:
            lines = self.visible_log_lines(lines)
        return self.select((line.fill(self.datamgr) for line in lines), cs)

    def statsify_result(self, filtresult):
        """Applies the stats filter functions to the result.

        Explanation:
        stats_group_by is ["service_description", "host_name"]
        filtresult is a list of elements which have, among others, service_description and host_name attributes

        Step 1:
        groupedresult is a dict where the keys are unique combinations of the stats_group_by attributes
                                where the values are arrays of elements which have those attributes in common
        Example:
            groupedresult[("host1","svc1")] = { host_name: "host1", service_description: "svc1", state: 2, in_downtime: 0 }
            groupedresult[("host1","svc2")] = { host_name: "host1", service_description: "svc2", state: 0, in_downtime: 0 }
            groupedresult[("host1","svc2")] = { host_name: "host1", service_description: "svc2", state: 1, in_downtime: 1 }

        resultdict is a dict where the keys are unique combinations of the stats_group_by attributes
                            where the values are dicts
        resultdict values are dicts where the keys are attribute names from stats_group_by
                                   where the values are attribute values
        Example:
            resultdict[("host1","svc1")] = { host_name: "host1", service_description: "svc1" }
            resultdict[("host1","svc2")] = { host_name: "host1", service_description: "svc2" }
        These attributes are later used as output columns

        Step 2:
        Run the filters (1 filter for each Stats: statement) and the postprocessors (default: len)
        The filters are numbered. After each run, add the result to resultdictay as <filterno>: <result>
        Example for Stats: state = 0\nStats: state = 1\nStats: state = 2\nStats: state = 3\n
            resultdict[("host1","svc1")] = { host_name: "host1", service_description: "svc1", 0: 0, 1: 0, 2: 1, 3: 0 }
            resultdict[("host1","svc2")] = { host_name: "host1", service_description: "svc2", 0: 1, 1: 1, 2: 0, 3: 0 }

        Step 3:
        Create the final result array from resultdict

        """
        result = []
        resultdict = {}
        if self.stats_group_by:
            # stats_group_by is a list in newer implementations
            if isinstance(self.stats_group_by, list):
                self.stats_group_by = tuple(self.stats_group_by)
            else:
                self.stats_group_by = tuple([self.stats_group_by])
            # Break up filtresult and prepare resultdict
            # rseultarr is not a simple array (for a single result line)
            # It is a dict with the statsgroupyby: as key
            groupedresult = {}
            for elem in filtresult:
                values = [self.get_value(column, elem) for column in self.group_columns]
                group = repr(values)  # a value can be a list, which cannot be a key
                if group not in groupedresult:
                    groupedresult[group] = []
                    resultdict[group] = dict(zip(self.stats_group_by, values))
                groupedresult[group].append(elem)

        # The number of Stats: statements
        # For each statement there is one function on the stack
        maxidx = self.stats_filter_stack.qsize()
        for i in range(maxidx):
            # Stats:-statements were put on a Lifo, so we need to reverse the number
            #stats_number = str(maxidx - i - 1)
            stats_number = maxidx - i - 1
            # First, get a filter for the attributes mentioned in Stats: statements
            filtfunc = self.stats_filter_stack.get()
            # Then, postprocess (sum, max, min,...) the results
            postprocess = self.stats_postprocess_stack.get()
            if self.stats_group_by:
                # Calc statistics over _all_ elements of groups
                # which share the same stats_filter_by
                for group in groupedresult:
                    resultdict[group][stats_number] = postprocess(list(filter(filtfunc, groupedresult[group])))
            else:
                # Calc statistics over _all_ elements of filtresult
                if isinstance(filtresult, list):
                    resultdict[stats_number] = postprocess(list(filter(filtfunc, filtresult)))
                else:
                    # it's a generator
                    filtresult = list(filtresult)
                    resultdict[stats_number] = postprocess(list(filter(filtfunc, filtresult)))
        if self.stats_group_by:
            for group in resultdict:
                result.append(resultdict[group])
        else:
            # Without StatsGroupBy: we have only one line
            result = [resultdict]
        return result

    def compile_regex(self, pattern, flags=0):
        """A function which searches this regular expression in a text."""
        max_length = self.datamgr.rg.max_regex_length
        if len(pattern) > max_length:
            raise self.invalid('a regex cannot be longer than %d characters' % max_length)
        engine = regex or re
        try:
            search = engine.compile(pattern, flags).search
        except (engine.error, OverflowError, RecursionError) as exp:
            raise self.invalid("invalid regex '%s': %s" % (pattern, exp))
        if engine is re:
            return search

        def search_with_time_limit(text):
            start = time.monotonic()
            try:
                return search(text, timeout=max(self.regex_time_left, 0.001), concurrent=True)
            except TimeoutError:
                raise self.invalid("the regex '%s' takes too much time" % pattern)
            finally:
                self.regex_time_left -= time.monotonic() - start
        return search_with_time_limit

    def get_column(self, name):
        """The function which gives a column of the objects of this table"""
        column = getattr(self.table_class_map[self.table][1], 'lsm_' + name, None)
        if not callable(column):
            raise LiveStatusQueryError(450, name)
        return column

    def get_value(self, column, item):
        """The value of a column of an object, or the default one of its type"""
        try:
            value = column(item, self)
        except Exception as exp:
            # This object cannot have it, like the check of a service for the comment of a host
            value = None
            if column not in self.failed_columns:
                self.failed_columns.add(column)
                logger.debug("[Livestatus Query] No value of '%s' for a %s: %r",
                             column.description, type(item).__name__, exp)
        return column.default if value is None else value

    def make_filter(self, operator, attribute, reference):
        """
        A function which tells whether a column of an object fulfils a
        condition. A "!" before the operator negates it.
        """
        column = self.get_column(attribute)
        if attribute.endswith('custom_variables'):
            matches = self.make_custom_variable_matcher(operator.lstrip('!'), attribute, reference)
        elif column.datatype == list:
            matches = self.make_list_matcher(operator.lstrip('!'), reference)
        else:
            matches = self.make_value_matcher(operator.lstrip('!'), attribute, reference)
        negated = operator.startswith('!')

        def accept(item):
            try:
                return matches(self.get_value(column, item)) != negated
            except (TypeError, AttributeError):
                # The value has not the type of the column
                return matches(column.default) != negated
        return accept

    def make_custom_variable_matcher(self, operator, attribute, reference):
        """The reference is "NAME value". A variable that an object does not have is empty."""
        name, _, reference = reference.partition(' ')
        matches = self.make_value_matcher(operator, attribute, reference)

        def variable_matches(variables):
            # Not before: the header Separators can come after the Filter
            separator = self.response.separators.pipe
            pairs = (variable.split(separator, 1) if isinstance(variable, str) else variable
                     for variable in variables)
            return matches(next((str(value) for key, value in pairs if key == name), ''))
        return variable_matches

    def make_value_matcher(self, operator, attribute, reference):
        if operator in ('~', '~~'):
            search = self.compile_regex(reference, re.I if operator == '~~' else 0)
            return lambda value: search(str(value)) is not None
        converter = find_filter_converter(self.table, 'lsm_' + attribute)
        if converter:
            # The value of the object is a number, the reference must be one too
            try:
                reference = converter(reference)
            except ValueError:
                raise self.invalid("invalid value '%s' for column '%s'" % (reference, attribute))
        elif operator == '=~':
            reference = reference.lower()
            return lambda value: value.lower() == reference
        return {
            '=': lambda value: value == reference,
            '=~': lambda value: value == reference,
            '<': lambda value: value < reference,
            '>': lambda value: value > reference,
            '<=': lambda value: value <= reference,
            '>=': lambda value: value >= reference,
        }[operator]

    def make_list_matcher(self, operator, reference):
        """
        The operators have another meaning for a list, as in MK Livestatus:
        = is only for an empty list, >= is "contains", < is "does not contain",
        <= and > are the same without case. A regex must match one element.
        """
        lower_reference = reference.lower()

        def texts(values):
            # Not before: the header Separators can come after the Filter
            separator = self.response.separators.pipe
            # An element can be a number, or have several fields
            return [separator.join(str(field) for field in value)
                    if isinstance(value, (list, tuple)) else str(value) for value in values]

        def contains(values):
            return reference in texts(values)

        def contains_nocase(values):
            return lower_reference in [text.lower() for text in texts(values)]

        if operator in ('~', '~~'):
            search = self.compile_regex(reference, re.I if operator == '~~' else 0)
            return lambda values: any(search(text) for text in texts(values))
        return {
            '=': lambda values: not values and not reference,
            '=~': lambda values: not values and not reference,
            '>=': contains,
            '<': lambda values: not contains(values),
            '<=': contains_nocase,
            '>': lambda values: not contains_nocase(values),
        }[operator]

    def make_aggregator(self, name, attribute):
        """A function which computes the result of a Stats header for a list of objects"""
        column = self.get_column(attribute)
        if column.datatype not in (int, float, bool):
            raise self.invalid("the column '%s' is not a number" % attribute)

        def values(items):
            return [float(self.get_value(column, item)) for item in items]

        def average(items):
            return sum(values(items)) / len(items) if items else 0

        # Sum and average of the inverses, a null value has none
        def sum_of_inverses(items):
            return sum(1 / value for value in values(items) if value)

        # No element: all the results are 0
        return {
            'sum': lambda items: sum(values(items)),
            'max': lambda items: max(values(items), default=0),
            'min': lambda items: min(values(items), default=0),
            'avg': average,
            'std': lambda items: pstdev(values(items)) if items else 0,
            'suminv': sum_of_inverses,
            'avginv': lambda items: sum_of_inverses(items) / len(items) if items else 0,
        }[name]
