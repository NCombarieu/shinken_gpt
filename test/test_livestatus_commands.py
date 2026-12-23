#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""External commands received through Livestatus (COMMAND requests)."""

import unittest

import livestatus_testlib as lib


class TestCommandLines(lib.LivestatusTest):
    """Only a line feed ends a line: a comment cannot carry a second command."""

    # Everything str.splitlines() cuts on, besides the line feed.
    SEPARATORS = '\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029'

    def commands(self, broker):
        return [command.cmd_line for command in lib.drain(broker.from_q)]

    def test_no_injection_through_exotic_separators(self):
        broker = self.make_broker()
        for separator in self.SEPARATORS:
            self.assertEqual('', self.ask(
                broker, 'COMMAND [1] ADD_HOST_COMMENT;test_host_0;1;me;hello%s'
                        'COMMAND [1] SHUTDOWN_PROGRAM\n\n' % separator))
            self.assertEqual(['[1] ADD_HOST_COMMENT;test_host_0;1;me;hello '
                              'COMMAND [1] SHUTDOWN_PROGRAM'],
                             self.commands(broker), repr(separator))

    def test_exotic_separators_in_a_query(self):
        broker = self.make_broker()
        # One Filter line, whose value matches nothing. Cut in two, the
        # second half would be a valid header.
        for separator in self.SEPARATORS:
            self.assertEqual('\n', self.ask(
                broker, 'GET hosts\nColumns: name\nFilter: name = test_host_0%s'
                        'Limit: 1\n\n' % separator), repr(separator))

    def test_control_characters_are_replaced(self):
        broker = self.make_broker()
        self.ask(broker, 'COMMAND [1] ADD_HOST_COMMENT;test_host_0;1;me;a\x00b\x07c\x1b[31m'
                         '\x7f\td \u00e9t\u00e9 \u20ac\r\n\r\n')
        self.assertEqual(['[1] ADD_HOST_COMMENT;test_host_0;1;me;a b c [31m \td '
                          '\u00e9t\u00e9 \u20ac'], self.commands(broker))

    def test_several_commands_in_one_request(self):
        broker = self.make_broker()
        self.ask(broker, 'COMMAND [1] DISABLE_NOTIFICATIONS\r\n'
                         'COMMAND [2] ENABLE_NOTIFICATIONS\r\n\r\n')
        self.assertEqual(['[1] DISABLE_NOTIFICATIONS', '[2] ENABLE_NOTIFICATIONS'],
                         self.commands(broker))


if __name__ == '__main__':
    unittest.main()
