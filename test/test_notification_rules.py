"""When is a HARD problem notified?

The real loop of the scheduler runs, minute by minute, on a clock that only moves with
wait(). Only the poller and the reactionner are faked. A test looks at what the contacts
receive, not at the queues.
"""

import time

from conf_from_text import ConfFromText
from shinken_test import time_hacker, unittest

OK, WARNING, CRITICAL, UNKNOWN = range(4)
UP, DOWN = 0, 2

OBJECTS = """
define timeperiod{
    timeperiod_name day
    alias           from 9 to 18
    monday          09:00-18:00
    tuesday         09:00-18:00
    wednesday       09:00-18:00
    thursday        09:00-18:00
    friday          09:00-18:00
}
define contact{
    contact_name                    admin
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_options       d,u,r,f,s
    service_notification_options    w,u,c,r,f,s
    host_notification_commands      check
    service_notification_commands   check
}
define contact{
    contact_name                    day-worker
    host_notification_period        day
    service_notification_period     day
    host_notification_options       d,u,r
    service_notification_options    w,u,c,r
    host_notification_commands      check
    service_notification_commands   check
}
define host{
    use                     gen-host
    name                    a-host
    register                0
    check_interval          5
    retry_interval          1
    max_check_attempts      2
    notification_interval   0
    flap_detection_enabled  0
    contacts                admin
}
define service{
    use                     gen-service
    name                    a-service
    register                0
    notification_interval   0
    flap_detection_enabled  0
    contacts                admin
}
define service{
    use                     a-service
    name                    passive-service
    register                0
    active_checks_enabled   0
    passive_checks_enabled  1
    max_check_attempts      1
}
define host{
    use                     a-host
    host_name               srv
}
"""


class NotificationTest(ConfFromText):

    def start(self, objects, at='09:00'):
        """Start a scheduler with these objects, on a Monday, at this local time."""
        offset = time_hacker.my_offset
        self.addCleanup(setattr, time_hacker, 'my_offset', offset)
        hour, minute = at.split(':')
        monday = time.mktime((2030, 1, 7, int(hour), int(minute), 0, 0, 0, -1))
        time_hacker.time_warp(monday - time.time())
        self.load(OBJECTS + objects)
        self.assert_correct()
        self.codes = {}  # result of the checks by object, OK by default
        self.sent = []  # (minute, contact, message)
        self.minute = 0

    def service(self, name, host='srv'):
        return self.sched.services.find_srv_by_name_and_hostname(host, name)

    def host(self, name='srv'):
        return self.sched.hosts.find_by_name(name)

    def command(self, line):
        self.sched.run_external_command('[%d] %s' % (time.time(), line))

    def passive(self, item, code):
        self.command('PROCESS_SERVICE_CHECK_RESULT;%s;%s;%d;passive'
                     % (item.host.get_name(), item.get_name(), code))

    def downtime(self, item, minutes):
        kind, name = 'HOST', item.get_name()
        if item.my_type == 'service':
            kind, name = 'SVC', '%s;%s' % (item.host.get_name(), name)
        now = time.time()
        self.command('SCHEDULE_%s_DOWNTIME;%s;%d;%d;1;0;0;admin;work'
                     % (kind, name, now, now + minutes * 60))

    def wait(self, minutes):
        for _ in range(minutes):
            time.sleep(60)
            self.minute += 1
            self.one_loop()

    def one_loop(self):
        for (name, function, _) in self.sched.recurrent_works.values():
            if name not in ('update_retention_file', 'send_broks_to_modules'):
                function()
        for check in self.sched.get_to_run_checks(True, False, worker_name='poller'):
            item = self.sched.checks[check.id].ref
            check.check_time = time.time()
            check.exit_status = self.codes.get(item, OK)
            check.get_outputs('output', 9000)
            check.status = 'done'
            self.sched.waiting_results.append(check)
        for action in self.sched.get_to_run_checks(False, True, worker_name='reactionner'):
            action.check_time = time.time()
            action.exit_status = 0
            action.status = 'done'
            notification = self.sched.actions[action.id]
            if notification.is_a == 'notification':
                item = notification.ref
                message = notification.type
                if message in ('PROBLEM', 'RECOVERY'):
                    message = item.state
                self.sent.append((self.minute, notification.contact.get_name(),
                                  '%s %s' % (item.get_name(), message)))
            self.sched.waiting_results.append(action)

    def messages(self, contact='admin', clear=True):
        """What this contact received since the last call."""
        res = [message for (_, name, message) in self.sent if name == contact]
        if clear:
            self.sent = []
        return res

    def minutes(self, contact='admin'):
        return [minute for (minute, name, _) in self.sent if name == contact]


class TestPeriodOfTheContact(NotificationTest):
    """The period of a contact is looked at when the message leaves, not when the check ran."""

    PASSIVE = """
define service{
    use                     passive-service
    host_name               srv
    service_description     backup
    notification_interval   30
    contacts                day-worker
}
"""

    def test_night_failure_of_a_passive_service(self):
        self.start(self.PASSIVE, at='19:50')
        backup = self.service('backup')
        self.passive(backup, OK)
        self.wait(10)
        self.passive(backup, CRITICAL)
        self.wait(12 * 60)  # 8:00
        self.assertEqual([], self.messages('day-worker'))
        self.wait(2 * 60)  # 10:00
        self.assertEqual(['backup CRITICAL'], self.messages('day-worker')[:1])

    def test_day_failure_does_not_wake_up_the_contact(self):
        self.start(self.PASSIVE, at='16:50')
        backup = self.service('backup')
        self.passive(backup, OK)
        self.wait(10)
        self.passive(backup, CRITICAL)
        self.wait(15 * 60)  # 8:00
        minutes = self.minutes('day-worker')
        self.assertTrue(minutes)
        self.assertLessEqual(max(minutes), 71)  # 18:00

    def test_night_failure_of_a_host(self):
        self.start("""
define host{
    use                     a-host
    host_name               passive
    active_checks_enabled   0
    max_check_attempts      1
    notification_interval   30
    contacts                day-worker
}
""", at='19:50')
        host = self.host('passive')
        self.command('PROCESS_HOST_CHECK_RESULT;passive;0;passive')
        self.wait(10)
        self.command('PROCESS_HOST_CHECK_RESULT;passive;2;passive')
        self.wait(12 * 60)
        self.assertEqual(('DOWN', 'HARD'), (host.state, host.state_type))
        self.assertEqual([], self.messages('day-worker'))
        self.wait(2 * 60)
        self.assertEqual(['passive DOWN'], self.messages('day-worker')[:1])


if __name__ == '__main__':
    unittest.main()
