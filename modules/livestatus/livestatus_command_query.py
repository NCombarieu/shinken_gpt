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

from .livestatus_lines import replace_control_characters, split_lines
from .livestatus_query import LiveStatusQuery
from shinken.external_command import ExternalCommand, ExternalCommandManager
from shinken.log import logger


# How many arguments name the target of a command, by type of the first one.
# No argument is shown for the other types.
_TARGET_SIZES = {'service': 2, 'host': 1, 'host_group': 1, 'service_group': 1, 'contact': 1,
                 'contact_group': 1, 'to_int': 1, 'id': 1}


def describe_command(cmd_line):
    """The name and the target of an external command, for the logs.

    The other arguments are left out: the text of a comment or the value of a
    custom variable may be private.
    """
    name, *args = cmd_line.split('] ', 1)[-1].split(';')
    arg_types = ExternalCommandManager.commands.get(name, {}).get('args') or [None]
    return ';'.join([name[:100]] + args[:_TARGET_SIZES.get(arg_types[0], 0)])


class LiveStatusCommandQuery(LiveStatusQuery):

    my_type = 'command'

    # Who sent the command: address of the client, and contact that it declares
    # with an AuthUser header. Nothing proves this name.
    client = 'unknown'
    declared_user = ''

    def parse_input(self, data):
        """Parse the lines of a livestatus request.

        This function looks for keywords in input lines and
        sets the attributes of the request object

        """
        for line in split_lines(data):
            line = line.strip()
            # Tools like NagVis send KEYWORK:option, and we prefer to have
            # a space following the:
            if ':' in line and ' ' not in line:
                line = line.replace(':', ': ')
            keyword = line.split(' ')[0].rstrip(':')
            if keyword == 'COMMAND':
                self.extcmd = replace_control_characters(line.partition(' ')[2])
            else:
                # This line is not valid or not implemented
                logger.warning("[Livestatus Broker Command Query] Received a line of input "
                               "which i can't handle: '%s'" % line)
                pass

    def launch_query(self):
        """ Prepare the request object's filter stacks """

        # The Response object needs to access the Query
        self.response.load(self)

        if self.extcmd:
            logger.info("[Livestatus] Command from %s (AuthUser: %s): %s", self.client,
                        self.declared_user or 'none', describe_command(self.extcmd))
            # External command are send back to broker
            # TODO: check and clean this:
            # Somehow this line seems to prevent us from sending external
            # commands from THruk with accents:
            # self.extcmd = self.extcmd.decode('utf8', 'replace')
            e = ExternalCommand(self.extcmd)
            self.return_queue.put(e)
        return []
