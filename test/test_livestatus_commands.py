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

import socket
import unittest

import livestatus_testlib as lib

from livestatus.livestatus_command_query import describe_command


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


class TestCommandAccess(lib.LivestatusTest):
    """Who may send commands, and what is logged."""

    QUERY = 'GET contacts\nColumns: name\nResponseHeader: fixed16\n'

    def test_allowed_by_default(self):
        for options in ({}, {'allow_commands': '1'}, {'allow_commands': 'on'}):
            broker = self.make_broker(**options)
            self.assertEqual('', self.ask(broker, 'COMMAND [1] DISABLE_NOTIFICATIONS\n\n'))
            self.assertEqual(1, len(lib.drain(broker.from_q)))

    def test_invalid_value(self):
        for value in ('', '2', 'maybe'):
            with self.assertRaisesRegex(ValueError, 'allow_commands'):
                self.make_broker(allow_commands=value)

    def test_read_only(self):
        broker = self.make_broker(allow_commands='0')
        with self.assertLogs('Shinken', 'WARNING') as logs:
            # No answer: like the one of an accepted command, the client does
            # not expect it. With KeepAlive it would be read as the next one.
            _, sock = self.connect(broker)
            sock.sendall(b'COMMAND [1] DISABLE_HOST_CHECK;srv-1\nKeepAlive: on\n\n')
            sock.sendall(self.QUERY.encode() + b'\n')
            self.assertEqual((200, b'test_contact\n'), lib.read_fixed16(sock))
            # Error 403 when the client asks for an answer
            for request in ('COMMAND [1] DISABLE_HOST_CHECK;srv-1\nResponseHeader: fixed16\n\n',
                            'COMMAND [1] DISABLE_HOST_CHECK;srv-1\n' + self.QUERY + '\n'):
                self.assertRegex(self.ask(broker, request), '^403 +[0-9]+\n.*commands')
        self.assertEqual([], lib.drain(broker.from_q))
        self.assertEqual(3, len(logs.output))
        for line in logs.output:
            self.assertIn('Command from 192.0.2.7:41234 (AuthUser: none) refused', line)
            self.assertIn('DISABLE_HOST_CHECK;srv-1', line)

    def test_acknowledgement(self):
        """The headers sent with a command are not another query."""
        broker = self.make_broker()
        for headers, answer in (('', ''),
                                ('AuthUser: bob\n', ''),
                                ('KeepAlive: on\n', ''),
                                ('ResponseHeader: fixed16\n', '200           1\n\n')):
            for commands in (1, 2):
                request = 'COMMAND [1] DISABLE_NOTIFICATIONS\n' * commands + headers + '\n'
                self.assertEqual(answer, self.ask(broker, request), request)
                self.assertEqual(commands, len(lib.drain(broker.from_q)), request)

    def test_command_with_a_query(self):
        broker = self.make_broker()
        self.assertEqual('200          13\ntest_contact\n',
                         self.ask(broker, 'COMMAND [1] DISABLE_NOTIFICATIONS\n'
                                          + self.QUERY + '\n'))
        self.assertEqual(1, len(lib.drain(broker.from_q)))

    def test_empty_command(self):
        broker = self.make_broker()
        for request in ('COMMAND\n\n', 'COMMAND \n\n'):
            self.assertEqual('', self.ask(broker, request))
        self.assertEqual([], lib.drain(broker.from_q))

    def audit_lines(self, broker, request, address=lib.CLIENT_ADDRESS):
        with self.assertLogs('Shinken', 'INFO') as logs:
            thread, sock = self.connect(broker, address=address)
            sock.sendall(request.encode('utf-8'))
            sock.shutdown(socket.SHUT_WR)
            lib.read_all(sock)
        return [record.getMessage() for record in logs.records
                if 'Command from' in record.getMessage()]

    def test_audit_line(self):
        broker = self.make_broker()
        self.assertEqual(
            ['[Livestatus] Command from 192.0.2.7:41234 (AuthUser: bob): '
             'CHANGE_CUSTOM_SVC_VAR;srv-1;Load'],
            self.audit_lines(broker, 'COMMAND [1] CHANGE_CUSTOM_SVC_VAR;srv-1;Load;_KEY;secret\n'
                                     'AuthUser: bob\n\n'))
        self.assertEqual(
            ['[Livestatus] Command from unix socket (AuthUser: none): DISABLE_NOTIFICATIONS',
             '[Livestatus] Command from unix socket (AuthUser: none): DEL_HOST_COMMENT;12'],
            self.audit_lines(broker, 'COMMAND [1] DISABLE_NOTIFICATIONS\n'
                                     'COMMAND [1] DEL_HOST_COMMENT;12\n\n', address=''))

    def test_description(self):
        for command, expected in (
                ('[1] ADD_HOST_COMMENT;srv-1;1;bob;private text', 'ADD_HOST_COMMENT;srv-1'),
                ('[1] ACKNOWLEDGE_SVC_PROBLEM;srv-1;Load;1;1;1;bob;text',
                 'ACKNOWLEDGE_SVC_PROBLEM;srv-1;Load'),
                ('[1] CHANGE_CUSTOM_CONTACT_VAR;bob;_PASSWORD;secret',
                 'CHANGE_CUSTOM_CONTACT_VAR;bob'),
                ('[1] SCHEDULE_HOSTGROUP_HOST_DOWNTIME;web;1;2;1;0;1;bob;text',
                 'SCHEDULE_HOSTGROUP_HOST_DOWNTIME;web'),
                ('[1] CHANGE_GLOBAL_HOST_EVENT_HANDLER;restart!secret',
                 'CHANGE_GLOBAL_HOST_EVENT_HANDLER'),
                ('[1] UNKNOWN;secret', 'UNKNOWN'),
                ('[1] SHUTDOWN_PROGRAM', 'SHUTDOWN_PROGRAM'),
                ('DISABLE_HOST_CHECK', 'DISABLE_HOST_CHECK'),
                ('', '')):
            self.assertEqual(expected, describe_command(command))


if __name__ == '__main__':
    unittest.main()
