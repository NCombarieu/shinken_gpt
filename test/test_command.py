#!/usr/bin/env python
# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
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

#
# This file is used to test reading and processing of config files
#

from __future__ import absolute_import
from shinken_test import *

from shinken.commandcall import CommandCall
from shinken.objects import Command, Commands


class TestCommand(ShinkenTest):
    # setUp is inherited from ShinkenTest

    def test_command(self):
        t = {'command_name': 'check_command_test',
             'command_line': '/tmp/dummy_command.sh $ARG1$ $ARG2$',
             'poller_tag': 'DMZ'
             }
        c = Command(t)
        self.assertEqual('check_command_test', c.command_name)
        b = c.get_initial_status_brok()
        self.assertEqual('initial_command_status', b.type)

        # now create a commands packs
        cs = Commands([c])
        dummy_call = "check_command_test!titi!toto"
        cc = CommandCall(cs, dummy_call)
        self.assertEqual(True, cc.is_valid())
        self.assertEqual(c, cc.command)
        self.assertEqual('DMZ', cc.poller_tag)

    # The values of the configuration files are strings
    def test_types_of_the_properties(self):
        c = Command({'command_name': 'typed', 'command_line': 'x', 'timeout': '5',
                     'priority': '50', 'enable_environment_macros': '0'})
        self.assertEqual((5, 50, False), (c.timeout, c.priority, c.enable_environment_macros))
        c = Command({'command_name': 'default', 'command_line': 'x'})
        self.assertEqual((-1, 100, False), (c.timeout, c.priority, c.enable_environment_macros))
        self.assertEqual([], c.configuration_errors)

    def test_bad_types(self):
        c = Command({'command_name': 'bad', 'command_line': 'x', 'timeout': 'five',
                     'enable_environment_macros': 'maybe'})
        with self.assertLogs(logger, 'ERROR') as logs:
            self.assertFalse(Commands([c]).is_correct())
        for prop in ('timeout', 'enable_environment_macros'):
            self.assertEqual(1, len([l for l in logs.output if "parameter '%s'" % prop in l]))

    # The option of the command enables the environment macros, if the global one does not
    def test_enable_environment_macros(self):
        host = self.sched.hosts.find_by_name('test_host_0')
        host.__class__.enable_environment_macros = False
        self.addCleanup(setattr, host.__class__, 'enable_environment_macros', True)
        for (params, expected) in (({}, False),
                                   ({'enable_environment_macros': '0'}, False),
                                   ({'enable_environment_macros': '1'}, True)):
            command = Command(dict(params, command_name='env', command_line='x'))
            host.check_command = CommandCall(Commands([command]), 'env')
            host.checks_in_progress = []
            host.actions = []
            host.launch_check(0, force=True)
            self.assertEqual(expected, bool(host.actions[0].env), params)


if __name__ == '__main__':
    unittest.main()
