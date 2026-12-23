#!/usr/bin/env python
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

"""Every external command works with valid arguments."""

from shinken_test import *
from shinken.objects.timeperiod import Timeperiod

VALUES = {
    'host': 'test_host_0', 'service': 'test_host_0;test_ok_0', 'contact': 'test_contact',
    'time_period': 'none', 'command': 'eventhandler', 'host_group': 'hostgroup_01',
    'service_group': 'servicegroup_01', 'contact_group': 'test_contact',
    'author': 'admin', 'to_bool': '1', 'to_int': '1', 'id': '0', None: 'text',
}


class TestAllExternalCommands(ShinkenTest):

    def setUp(self):
        super().setUp()
        self.host = self.sched.hosts.find_by_name('test_host_0')
        self.svc = self.sched.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')
        self.contact = self.sched.contacts.find_by_name('test_contact')
        never = Timeperiod({'timeperiod_name': 'none', 'alias': 'Never'})
        never.fill_default()
        self.sched.external_command.timeperiods.add_item(never)

    def _cmd(self, line):
        self.sched.run_external_command('[%d] %s' % (time.time(), line))

    def test_every_command_with_valid_arguments(self):
        for name, entry in sorted(ExternalCommandManager.commands.items()):
            # These ones wait for an administrator command
            if name in ('RESTART_PROGRAM', 'RESTART_PROCESS', 'RELOAD_CONFIG'):
                continue
            self.clear_logs()
            self._cmd(';'.join([name] + [VALUES[arg] for arg in entry['args']]))
            self.assert_no_log_match('ERROR')
            if entry.get('unsupported'):
                self.assert_any_log_match("WARNING.*%s.* is not supported" % name)
            else:
                self.assert_no_log_match('WARNING.*(alformed|ignored|nknown|supported)')
                self.assertTrue(callable(getattr(self.sched.external_command, name)))

    def test_contactgroup_notifications(self):
        for kind, prop in (('HOST', 'host_notifications_enabled'),
                           ('SVC', 'service_notifications_enabled')):
            for action, expected in (('DISABLE', False), ('ENABLE', True)):
                self._cmd('%s_CONTACTGROUP_%s_NOTIFICATIONS;test_contact' % (action, kind))
                self.assertIs(expected, getattr(self.contact, prop))

    def test_contact_notification_timeperiod(self):
        """The new period is used, and only for this contact"""
        now = time.time()
        shared = list(self.contact.notificationways)
        for kind, prop, wants, state in (
                ('HOST', 'host_notification_period', 'want_host_notification', 'DOWN'),
                ('SVC', 'service_notification_period', 'want_service_notification', 'CRITICAL')):
            self.assertTrue(getattr(self.contact, wants)(now, state, 'PROBLEM', 3))
            self._cmd('CHANGE_CONTACT_%s_NOTIFICATION_TIMEPERIOD;test_contact;none' % kind)
            self.assertFalse(getattr(self.contact, wants)(now, state, 'PROBLEM', 3))
            self.assertEqual('none', getattr(self.contact, prop))
            self.assertEqual(['24x7'], [getattr(nw, prop).get_name() for nw in shared])
            broks = [b for b in self.sched.broks if b.type == 'update_contact_status']
            broks[-1].prepare()
            self.assertEqual('none', broks[-1].data[prop])
        self.assertEqual(65536, self.contact.modified_host_attributes)
        self.assertEqual(65536, self.contact.modified_service_attributes)
        self.assertEqual(0, self.contact.modified_attributes)

    def test_first_check_interval(self):
        """A check is planned at once for an object that had no regular check"""
        for item, line in ((self.host, 'HOST_CHECK_INTERVAL;test_host_0;5'),
                           (self.svc, 'SVC_CHECK_INTERVAL;test_host_0;test_ok_0;5')):
            item.check_interval = 0
            item.next_chk = 0
            item.checks_in_progress = []
            self._cmd('CHANGE_NORMAL_' + line)
            self.assertEqual(5, item.check_interval)
            self.assertLessEqual(abs(item.next_chk - time.time()), 2)


if __name__ == '__main__':
    unittest.main()
