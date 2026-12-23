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

from __future__ import print_function
from __future__ import absolute_import
from shinken_test import *

from conf_from_text import ConfFromText
from shinken.commandcall import CommandCall
from shinken.notification import Notification


class TestConfig(ShinkenTest):
    # setUp is inherited from ShinkenTest

    def test_raise_warning_on_notification_errors(self):
        host = self.sched.hosts.find_by_name("test_host_0")
        host.checks_in_progress = []
        host.act_depend_of = []  # ignore the router
        cmd = CommandCall(self.sched.commands, 'bad-command')
        contact = self.sched.contacts.find_by_name('test_contact')
        # Create a dummy notif
        n = Notification('PROBLEM', 'scheduled', './BADCOMMAND', cmd, host, contact, 0)
        n.execute()
        deadline = time.monotonic() + 10
        while n.status != 'done' and time.monotonic() < deadline:
            time.sleep(0.05)
            n.check_finished(8000)
        self.sched.actions[n.id] = n
        self.sched.put_results(n)
        self.assert_any_log_match("The notification command 'bad-command' for contact "
                                  "'test_contact' and host 'test_host_0' raised an error")


class TestSecretsInTheLog(ConfFromText):
    """The arguments of a command can be passwords, tokens... The log only has its name."""

    OBJECTS = """
define command{
    command_name    notify
    command_line    /bin/notify $ARG1$
}
define contact{
    contact_name                    ann
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_options       d,u,r,f,s
    service_notification_options    w,u,c,r,f,s
    host_notification_commands      notify!s3cr3t
    service_notification_commands   notify!s3cr3t
}
define host{
    use                     gen-host
    host_name               h
    contacts                ann
    notification_period     24x7
    max_check_attempts      1
    event_handler           notify!s3cr3t
    event_handler_enabled   1
    snapshot_enabled        1
    snapshot_command        notify!s3cr3t
    snapshot_criteria       d
}
define service{
    use                     gen-service
    host_name               h
    service_description     s
    contacts                ann
    notification_period     24x7
    max_check_attempts      1
    event_handler           notify!s3cr3t
    event_handler_enabled   1
    snapshot_enabled        1
    snapshot_command        notify!s3cr3t
    snapshot_criteria       c
}
"""

    def notify(self, item, **values):
        """Notify a problem of the item, the command gives this result"""
        self.clear_logs()
        self.fake_check(item, 2, 'BAD')
        self.sched.consume_results()
        self.sched.get_new_actions()
        self.sched.scatter_master_notifications()
        notification, = [a for a in self.sched.actions.values()
                         if a.is_a == 'notification' and a.contact]
        self.assertEqual('/bin/notify s3cr3t', notification.command)
        result = notification.copy_shell()
        result.output = ''
        result.check_time = time.time()
        for name, value in values.items():
            setattr(result, name, value)
        self.sched.waiting_results.append(result)
        self.sched.consume_results()

    def check_logs(self, failure, **values):
        for name in ('h', 'h/s'):
            self.load(self.OBJECTS)
            self.assert_correct()
            host = self.sched.hosts.find_by_name('h')
            item = host if name == 'h' else host.services[0]
            host.state = 'UP'
            self.notify(item, **values)
            kind, place = item.my_type, name.replace('/', ';')
            state = 'DOWN' if kind == 'host' else 'CRITICAL'
            for line in (
                    '%s NOTIFICATION: ann;%s;%s;notify;BAD' % (kind.upper(), place, state),
                    '%s EVENT HANDLER: %s;%s;HARD;1;notify' % (kind.upper(), place, state),
                    '%s SNAPSHOT: %s;%s;HARD;1;notify' % (kind.upper(), place, state),
                    "The notification command 'notify' for contact 'ann' and %s '%s' %s"
                    % (kind, name, failure)):
                self.assertIn(line + '\n', self.logs() + '\n')
            self.assertNotIn('s3cr3t', self.logs())

    def test_error(self):
        self.check_logs("raised an error (exit code=2): 'no relay'",
                        status='done', exit_status=2, output='no relay')

    def test_timeout(self):
        self.check_logs('timed out after 30 seconds',
                        status='timeout', exit_status=3, execution_time=30.2)


if __name__ == '__main__':
    unittest.main()
