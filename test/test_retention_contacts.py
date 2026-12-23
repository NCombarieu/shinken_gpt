#!/usr/bin/env python

# The retention keeps the downtimes of the contacts, and what the external
# commands changed in them.

import pickle
import time

from conf_from_text import ConfFromText, contacts, unittest

from shinken.contactdowntime import ContactDowntime

PERIODS = """
define timeperiod{
    timeperiod_name never
    alias           never
}
define timeperiod{
    timeperiod_name old
    alias           deleted later
}
"""
CONTACT = """
define contact{
    contact_name                    simple
    host_notifications_enabled      1
    service_notifications_enabled   1
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_options       d,r
    service_notification_options    c,r
    host_notification_commands      check
    service_notification_commands   check
    _PHONE                          0
    _ROOM                           1
}
"""
OBJECTS = contacts('ann', 'bob') + PERIODS + CONTACT + """
define contactgroup{
    contactgroup_name   team
    members             ann,simple
}
define host{
    use                 gen-host
    host_name           h
    notification_options d,r
    contacts            ann
}
"""


class TestRetentionContacts(ConfFromText):

    def command(self, *lines):
        for line in lines:
            self.sched.run_external_command('[%d] %s' % (time.time(), line))

    def restart(self, objects=OBJECTS, change=None):
        """Load the configuration again, with the retention of the current scheduler."""
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data(), 2))
        if change:
            change(data)
        self.load(objects)
        self.assert_correct()
        self.sched.restore_retention_data(data)
        return self.contact('ann'), self.contact('simple')

    def contact(self, name):
        return self.sched.contacts.find_by_name(name)

    def notified(self):
        """Tell if ann is notified when the host goes down."""
        host = self.sched.hosts.find_by_name('h')
        self.scheduler_loop(1, [[host, 0, 'UP']])
        self.clear_logs()
        self.scheduler_loop(2, [[host, 2, 'DOWN']])
        return 'HOST NOTIFICATION: ann;h;DOWN' in self.logs()

    def test_downtimes(self):
        self.load(OBJECTS)
        now = int(time.time())
        self.command('SCHEDULE_CONTACT_DOWNTIME;ann;%d;%d;admin;é;away' % (now, now + 600),
                     'SCHEDULE_CONTACT_DOWNTIME;ann;%d;%d;admin;later' % (now + 5000, now + 6000))
        self.sched.update_downtimes_and_comments()
        ids = [dt.id for dt in self.contact('ann').downtimes]
        ContactDowntime.id = 1

        ann = self.restart()[0]
        self.assertEqual(ids, [dt.id for dt in ann.downtimes])
        self.assertEqual(ann.downtimes, list(self.sched.contact_downtimes.values()))
        self.assertEqual([ann, ann], [dt.ref for dt in ann.downtimes])
        self.assertEqual(('admin', 'é;away', now, now + 600, True), (
            ann.downtimes[0].author, ann.downtimes[0].comment, ann.downtimes[0].start_time,
            ann.downtimes[0].end_time, ann.downtimes[0].is_in_effect))
        self.assertEqual([], self.contact('bob').downtimes)
        # A new one does not take the id of another one
        self.command('SCHEDULE_CONTACT_DOWNTIME;bob;%d;%d;admin;x' % (now, now + 600))
        self.assertGreater(self.contact('bob').downtimes[0].id, max(ids))

        # It is effective, it ends, and the other one can be cancelled
        self.assertFalse(self.notified())
        time.sleep(601)
        self.sched.update_downtimes_and_comments()
        self.assert_any_log_match('CONTACT DOWNTIME ALERT: ann;STOPPED')
        self.assertEqual(ids[1:], [dt.id for dt in ann.downtimes])
        self.command('DEL_CONTACT_DOWNTIME;%d' % ids[1])
        self.sched.update_downtimes_and_comments()
        self.assertEqual([], ann.downtimes)
        self.assertEqual({}, self.sched.contact_downtimes)
        self.assertTrue(self.notified())

    def test_notifications_disabled(self):
        self.load(OBJECTS)
        self.command('DISABLE_CONTACT_HOST_NOTIFICATIONS;ann',
                     'DISABLE_CONTACT_SVC_NOTIFICATIONS;simple')
        ann, simple = self.restart()
        self.assertEqual((False, True),
                         (ann.host_notifications_enabled, ann.service_notifications_enabled))
        self.assertEqual((True, False),
                         (simple.host_notifications_enabled, simple.service_notifications_enabled))
        self.assertFalse(self.notified())
        # And after a second restart
        ann = self.restart()[0]
        self.command('ENABLE_CONTACT_HOST_NOTIFICATIONS;ann')
        ann = self.restart()[0]
        self.assertTrue(ann.host_notifications_enabled)
        self.assertTrue(self.notified())

    def test_configuration_wins_if_not_modified(self):
        self.load(OBJECTS)
        # Only one of the two is modified
        self.command('DISABLE_CONTACT_SVC_NOTIFICATIONS;simple',
                     'CHANGE_CONTACT_SVC_NOTIFICATION_TIMEPERIOD;simple;never',
                     'CHANGE_CUSTOM_CONTACT_VAR;simple;_PHONE;2')
        objects = OBJECTS.replace('host_notifications_enabled      1',
                                  'host_notifications_enabled      0')
        objects = objects.replace('host_notification_period        24x7',
                                  'host_notification_period        old')
        objects = objects.replace('_ROOM                           1',
                                  '_ROOM                           3')
        simple = self.restart(objects)[1]
        self.assertEqual((False, 'old', '3'), (
            simple.host_notifications_enabled, simple.host_notification_period,
            simple.customs['_ROOM']))
        self.assertEqual((False, 'never', '2'), (
            simple.service_notifications_enabled, simple.service_notification_period,
            simple.customs['_PHONE']))

    def test_periods(self):
        self.load(OBJECTS)
        self.assertTrue(self.notified())
        self.command('CHANGE_CONTACT_HOST_NOTIFICATION_TIMEPERIOD;ann;never',
                     'CHANGE_CONTACT_SVC_NOTIFICATION_TIMEPERIOD;simple;old')
        for _ in range(2):
            ann, simple = self.restart()
            self.assertEqual(('never', 'old', '24x7'), (
                ann.host_notification_period, simple.service_notification_period,
                simple.host_notification_period))
            self.assertEqual(
                [('never', '24x7')],
                [(nw.host_notification_period.get_name(),
                  nw.service_notification_period.get_name()) for nw in ann.notificationways])
            # Its notification way is shared with ann
            self.assertEqual('24x7', self.contact('bob').notificationways[0].
                             host_notification_period.get_name())
            self.assertFalse(self.notified())

        # The period is gone
        objects = OBJECTS.replace('timeperiod_name old', 'timeperiod_name new')
        for warning in (True, False):
            simple = self.restart(objects)[1]
            self.assertEqual('24x7', simple.service_notification_period)
            self.assertEqual('24x7', simple.notificationways[0].
                             service_notification_period.get_name())
            self.assertEqual(warning, "The service_notification_period 'old'" in self.logs())
        self.assertEqual(0, simple.modified_service_attributes)

    def test_custom_variables(self):
        self.load(OBJECTS)
        self.command('CHANGE_CUSTOM_CONTACT_VAR;simple;_phone;2')
        self.assertEqual({}, self.contact('ann').modified_customs)
        for _ in range(2):
            simple = self.restart()[1]
            self.assertEqual({'_PHONE': '2', '_ROOM': '1'}, simple.customs)

    def test_file_of_an_older_version(self):
        self.load(OBJECTS)
        self.command('DISABLE_CONTACT_HOST_NOTIFICATIONS;ann')
        self.notified()
        ann = self.restart(change=lambda data: data.pop('contacts'))[0]
        self.assertTrue(ann.host_notifications_enabled)
        self.assertEqual('DOWN', self.sched.hosts.find_by_name('h').state)

    def test_contact_deleted_from_the_configuration(self):
        self.load(OBJECTS)
        now = int(time.time())
        self.command('SCHEDULE_CONTACT_DOWNTIME;bob;%d;%d;admin;x' % (now, now + 600))
        self.restart(OBJECTS.replace(contacts('bob'), ''))
        self.assertIsNone(self.contact('bob'))
        self.assertEqual({}, self.sched.contact_downtimes)


if __name__ == '__main__':
    unittest.main()
