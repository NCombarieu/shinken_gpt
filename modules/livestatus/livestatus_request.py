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

import time

from shinken.log import logger
from .livestatus_lines import replace_control_characters, split_lines
from .livestatus_query import LiveStatusQuery
from .livestatus_wait_query import LiveStatusWaitQuery
from .livestatus_command_query import LiveStatusCommandQuery, describe_command
from .livestatus_query_error import LiveStatusQueryError


class LiveStatusRequest:

    """A class describing a livestatus request."""

    def __init__(self, data, datamgr, query_cache, db, pnp_path, return_queue, counters,
                 allow_commands=True, client='unknown'):
        self.data = data
        self.allow_commands = allow_commands
        self.client = client  # name of the client, for the logs
        # Runtime data form the global LiveStatus object
        self.datamgr = datamgr
        self.query_cache = query_cache
        self.db = db
        self.pnp_path = pnp_path
        self.return_queue = return_queue
        self.counters = counters

        self.queries = []
        # A COMMAND has no answer, unless "ResponseHeader: fixed16" asks for one
        self.wants_acknowledgement = False
        # Set a timestamp for this specific request
        self.tic = time.time()

    def parse_input(self, data):
        """Parse the lines of a livestatus request.

        This function looks for keywords in input lines and
        sets the attributes of the request object

        """
        external_cmds = []
        query_cmds = []
        wait_cmds = []
        declared_user = ''
        is_query = False
        for line in split_lines(data):
            line = line.strip()
            # Tools like NagVis send KEYWORK:option, and we prefer to have
            # a space following the:
            if ':' in line and ' ' not in line:
                line = line.replace(':', ': ')
            keyword = line.split(' ')[0].rstrip(':')
            if len(line) == 0:
                pass
            elif keyword in ('GET',):
                is_query = True
                query_cmds.append(line)
                wait_cmds.append(line)
            elif keyword in ('WaitObject', 'WaitCondition', 'WaitConditionOr',
                             'WaitConditionAnd', 'WaitConditionNegate', 'WaitTrigger',
                             'WaitTimeout'):
                wait_cmds.append(line)
            elif keyword in ('COMMAND',):
                external_cmds.append(line)
            else:
                if keyword == 'AuthUser':
                    declared_user = replace_control_characters(line.partition(' ')[2])
                query_cmds.append(line)
        if len(external_cmds) > 0:
            if not is_query:
                # These headers go with the commands: there is nothing to query
                self.wants_acknowledgement = any(
                    line.startswith('ResponseHeader') and 'fixed16' in line
                    for line in query_cmds)
                query_cmds = []
            for external_cmd in external_cmds:
                query = LiveStatusCommandQuery(self.datamgr, self.query_cache, self.db,
                                               self.pnp_path, self.return_queue, self.counters)
                query.client = self.client
                query.declared_user = declared_user
                query.parse_input(external_cmd)
                if self.allow_commands:
                    self.queries.append(query)
                else:
                    logger.warning("[Livestatus] Command from %s (AuthUser: %s) refused, "
                                   "allow_commands is 0: %s", self.client, declared_user or 'none',
                                   describe_command(query.extcmd))
            if not self.allow_commands and (is_query or self.wants_acknowledgement):
                raise LiveStatusQueryError(403, 'external commands are disabled')
        if len(wait_cmds) > 1:
            query = LiveStatusWaitQuery(self.datamgr, self.query_cache, self.db,
                                        self.pnp_path, self.return_queue, self.counters)
            query.parse_input('\n'.join(wait_cmds))
            self.queries.append(query)
        if len(query_cmds) > 0:
            query = LiveStatusQuery(self.datamgr, self.query_cache, self.db,
                                    self.pnp_path, self.return_queue, self.counters)
            query.parse_input('\n'.join(query_cmds))
            self.queries.append(query)
