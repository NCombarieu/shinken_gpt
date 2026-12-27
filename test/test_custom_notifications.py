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

"""SEND_CUSTOM_HOST_NOTIFICATION and SEND_CUSTOM_SVC_NOTIFICATION."""

import pickle

from shinken_test import *
from shinken.notification import Notification

COMMAND_LINE = ('notify T=$NOTIFICATIONTYPE$ N=$%sNOTIFICATIONNUMBER$ A=$NOTIFICATIONAUTHOR$ '
                'AN=$NOTIFICATIONAUTHORNAME$ AA=$NOTIFICATIONAUTHORALIAS$ C=$NOTIFICATIONCOMMENT$')


class CustomNotificationsTest(ShinkenTest):

    def _prepare(self):
        self.host = self.sched.hosts.find_by_name('test_host_0')
        self.svc = self.sched.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')
        for item in (self.host, self.svc):
            item.checks_in_progress = []
            item.act_depend_of = []
        for name, kind in (('notify-host', 'HOST'), ('notify-service', 'SERVICE')):
            self.sched.commands.find_by_name(name).command_line = COMMAND_LINE % kind

    def _send(self, item, options=0, author='admin', comment='Hello'):
        """Send a custom notification and return the command lines that are launched"""
        cmd = ('SEND_CUSTOM_HOST_NOTIFICATION;test_host_0' if item is self.host
               else 'SEND_CUSTOM_SVC_NOTIFICATION;test_host_0;test_ok_0')
        self.clear_logs()
        self.sched.run_external_command('[%d] %s;%s;%s;%s' % (time.time(), cmd, options,
                                                             author, comment))
        self.sched.get_new_actions()
        self.sched.scatter_master_notifications()
        actions = self.sched.get_to_run_checks(False, True, worker_name='tester')
        for a in actions:
            a.exit_status = 0
            a.check_time = time.time()
            self.sched.put_results(a)
        self.sched.delete_zombie_actions()
        return [a.command for a in actions]


class TestCustomNotifications(CustomNotificationsTest):

    def setUp(self):
        super().setUp()
        self._prepare()

    def test_sent_whatever_the_state_is(self):
        for item, kind in ((self.host, 'HOST'), (self.svc, 'SERVICE')):
            self.assertEqual(['notify T=CUSTOM N=0 A=admin AN= AA= C=Hello'], self._send(item))
            self.assert_any_log_match('%s NOTIFICATION: test_contact;test_host_0;.*CUSTOM \\(' % kind)
            self.assertEqual({}, item.notifications_in_progress)
            self.assertEqual(0, item.current_notification_number)
            # Blocked for a problem or a recovery, not for a custom notification
            item.problem_has_been_acknowledged = True
            item.is_flapping = True
            item.scheduled_downtime_depth = 2
            item.last_chk = 0
            self.assertEqual(1, len(self._send(item)))

    def test_disabled_notifications(self):
        for item in (self.host, self.svc):
            item.notifications_enabled = False
            self.assertEqual([], self._send(item))
            self.assert_any_log_match("WARNING.*custom notification of 'admin' for "
                                      "'%s' is not sent" % item.get_full_name())
            self.assertEqual({}, item.notifications_in_progress)
            self.assertEqual(1, len(self._send(item, Notification.FORCED)))
            self.assert_no_log_match('WARNING')

    def test_contact_that_cannot_receive_it(self):
        contact = self.sched.contacts.find_by_name('test_contact')
        for item, prop in ((self.host, 'host_notifications_enabled'),
                           (self.svc, 'service_notifications_enabled')):
            setattr(contact, prop, False)
            self.assertEqual([], self._send(item))
            self.assert_any_log_match("WARNING.*no contact can receive it now")
            self.assertEqual(1, len(self._send(item, Notification.FORCED)))
            # Forced, with a notification interval of 0 too
            item.notification_interval = 0
            item.first_notification_delay = 0
            item.notifications_enabled = False
            self.assertEqual(1, len(self._send(item, Notification.FORCED)))

    def test_notification_number(self):
        self.scheduler_loop(3, [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']])
        self.assertEqual(1, self.svc.current_notification_number)
        self.assertIn(' N=1 ', self._send(self.svc)[0])
        self.assertEqual(1, self.svc.current_notification_number)
        self.assertIn(' N=2 ', self._send(self.svc, Notification.INCREMENT)[0])
        self.assertEqual(2, self.svc.current_notification_number)
        # The next problem notification follows
        master = [n for n in self.svc.notifications_in_progress.values() if n.type == 'PROBLEM']
        self.assertEqual([3], [n.notif_nb for n in master])
        # Not sent, not counted
        self.svc.contacts = []
        self.assertEqual([], self._send(self.svc, Notification.INCREMENT))
        self.assertEqual(2, self.svc.current_notification_number)

    def test_author_that_is_a_contact(self):
        contact = self.sched.contacts.find_by_name('test_contact')
        contact.alias = 'Test Contact'
        for author in ('test_contact', 'Test Contact'):
            self.assertEqual(
                ['notify T=CUSTOM N=0 A=%s AN=test_contact AA=Test Contact C=Hello' % author],
                self._send(self.svc, author=author))

    def test_text_is_cleaned(self):
        """Like the output of the plugins, it goes in a shell command"""
        self.assertEqual(['notify T=CUSTOM N=0 A=adminid AN= AA= C=x(id) id'],
                         self._send(self.svc, author='admin`id`', comment='x$(id) "id"'))

    def test_bad_options(self):
        self.assertEqual([], self._send(self.svc, '-1'))
        self.assertEqual([], self._send(self.svc, 'abc'))

    def test_author_of_acknowledgement_and_downtime(self):
        self.svc.notification_options = ['w', 'u', 'c', 'r', 'f', 's']
        self.scheduler_loop(3, [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']])
        now = int(time.time())
        for line, kind in (
                ('ACKNOWLEDGE_SVC_PROBLEM;test_host_0;test_ok_0;1;1;0;admin;Known', 'ACKNOWLEDGEMENT'),
                ('SCHEDULE_SVC_DOWNTIME;test_host_0;test_ok_0;%d;%d;1;0;0;admin;Known'
                 % (now, now + 600), 'DOWNTIMESTART')):
            self.sched.run_external_command('[%d] %s' % (now, line))
            self.sched.update_downtimes_and_comments()
            self.sched.get_new_actions()
            self.sched.scatter_master_notifications()
            actions = self.sched.get_to_run_checks(False, True, worker_name='tester')
            self.assertEqual(['notify T=%s N=1 A=admin AN= AA= C=Known' % kind],
                             [a.command for a in actions if kind in a.command])
            self.svc.problem_has_been_acknowledged = False

    def test_log_of_a_cancelled_downtime(self):
        """The type was in the log for a service, but not for a host"""
        now = int(time.time())
        self.scheduler_loop(1, [[self.host, 0, 'UP'], [self.svc, 0, 'OK']])
        for item, name in ((self.host, 'HOST_DOWNTIME;test_host_0'),
                           (self.svc, 'SVC_DOWNTIME;test_host_0;test_ok_0')):
            for obj in (item, self.sched.contacts.find_by_name('test_contact')):
                for notif_way in getattr(obj, 'notificationways', [obj]):
                    for prop in ('notification_options', 'host_notification_options',
                                 'service_notification_options'):
                        if hasattr(notif_way, prop):
                            setattr(notif_way, prop, ['s'])
            self.sched.run_external_command('[%d] SCHEDULE_%s;%d;%d;1;0;0;admin;x' % (
                now, name, now, now + 600))
            self.scheduler_loop(1, [])
            self.clear_logs()
            self.sched.run_external_command('[%d] DEL_%s;%d' % (
                now, name.split(';')[0], item.downtimes[0].id))
            self.scheduler_loop(1, [])
            self.assert_any_log_match('NOTIFICATION: test_contact;.*;DOWNTIMECANCELLED \\(')

    def test_notification_of_an_older_retention(self):
        n = Notification()
        state = n.__getstate__()
        for prop in ('author', 'author_name', 'author_alias', 'comment', 'options'):
            del state[prop]
        old = Notification.__new__(Notification)
        old.__setstate__(state)
        self.assertEqual(('', '', 0), (old.author, old.comment, old.options))
        self.assertEqual('admin', pickle.loads(pickle.dumps(Notification(author='admin'))).author)


class TestCustomNotificationsBroadcast(CustomNotificationsTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_escalations.cfg')
        self._prepare()

    def test_broadcast(self):
        def notified():
            for brok in self.sched.broks:
                brok.prepare()
            return sorted(li.split(';')[0].split()[-1]
                          for li in self.get_log_match('SERVICE NOTIFICATION'))

        self.assertTrue(self.svc.escalations)
        self._send(self.svc)
        normal = sorted(c.get_name() for c in self.svc.contacts)
        self.assertEqual(normal, notified())
        self._send(self.svc, Notification.BROADCAST)
        everybody = {c.get_name() for es in self.svc.escalations for c in es.contacts}
        self.assertGreater(len(everybody - set(normal)), 0)
        self.assertEqual(sorted(everybody | set(normal)), notified())


if __name__ == '__main__':
    unittest.main()
