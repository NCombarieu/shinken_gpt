"""When is a HARD problem notified?

The real loop of the scheduler runs, minute by minute, on a clock that only moves with
wait(). Only the poller and the reactionner are faked. A test looks at what the contacts
receive, not at the queues.
"""

import pickle
import time
from unittest import mock

from conf_from_text import ConfFromText
from shinken.notification import Notification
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
    notification_options    d,u,r,f,s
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
        # The first checks are at a random time
        patch = mock.patch('shinken.objects.schedulingitem.random.uniform', return_value=0.5)
        patch.start()
        self.addCleanup(patch.stop)
        self.objects = objects
        self.load(OBJECTS + objects)
        self.assert_correct()
        self.codes = {}  # result of the checks by object, OK by default
        self.sent = []  # (minute, contact, message)
        self.minute = 0
        # Differences with the clock of the scheduler, in seconds
        self.poller_clock = self.reactionner_clock = 0

    def restart(self, old='', new=''):
        """Restart the scheduler with its retention, and maybe another configuration"""
        data = pickle.dumps(self.sched.get_retention_data(), 2)
        codes = {item.get_full_name(): code for (item, code) in self.codes.items()}
        self.objects = self.objects.replace(old, new)
        self.load(OBJECTS + self.objects)
        self.assert_correct()
        items = list(self.sched.hosts) + list(self.sched.services)
        # The daemon reads the retention before it plans the first checks
        self.sched.checks.clear()
        for item in items:
            item.next_chk = 0
            item.actions = []
            item.checks_in_progress = []
        self.sched.restore_retention_data(pickle.loads(data))
        self.sched.schedule()
        self.codes = {item: codes.get(item.get_full_name(), OK) for item in items}

    def service(self, name, host='srv'):
        return self.sched.services.find_srv_by_name_and_hostname(host, name)

    def host(self, name='srv'):
        return self.sched.hosts.find_by_name(name)

    def command(self, line):
        self.sched.run_external_command('[%d] %s' % (time.time(), line))

    def passive(self, item, code):
        kind = 'HOST' if item.my_type == 'host' else 'SERVICE'
        self.command('PROCESS_%s_CHECK_RESULT;%s;%d;passive' % (kind, self.full_name(item), code))

    def full_name(self, item):
        """Its name in an external command"""
        return item.get_full_name().replace('/', ';')

    def downtime(self, item, minutes):
        kind = 'HOST' if item.my_type == 'host' else 'SVC'
        now = time.time()
        self.command('SCHEDULE_%s_DOWNTIME;%s;%d;%d;1;0;0;admin;work'
                     % (kind, self.full_name(item), now, now + minutes * 60))

    def wait(self, minutes, step=1):
        for _ in range(minutes // step):
            time.sleep(60 * step)
            self.minute += step
            self.one_loop()

    def recurrent_works(self):
        for (name, function, _) in self.sched.recurrent_works.values():
            if name not in ('update_retention_file', 'send_broks_to_modules'):
                function()

    def one_loop(self):
        self.recurrent_works()
        self.run_checks()
        self.recurrent_works()
        self.send_notifications()

    def run_checks(self):
        for check in self.sched.get_to_run_checks(True, False, worker_name='poller'):
            item = self.sched.checks[check.id].ref
            check.check_time = time.time() + self.poller_clock
            check.exit_status = self.codes.get(item, OK)
            check.get_outputs('output', 9000)
            check.status = 'done'
            self.sched.waiting_results.append(check)

    def send_notifications(self):
        for action in self.sched.get_to_run_checks(False, True, worker_name='reactionner'):
            action.check_time = time.time() + self.reactionner_clock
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


class TestOptionsOfTheContact(NotificationTest):

    def test_downtime_of_a_service(self):
        """The option s is read for the services too, and the one of the hosts is enough"""
        contact = """
define contact{
    contact_name                    %s
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_options       %s
    service_notification_options    %s
    host_notification_commands      check
    service_notification_commands   check
}
"""
        self.start(contact % ('for-service', 'd,r', 'c,r,s') +
                   contact % ('for-host', 'd,r,s', 'c,r') +
                   contact % ('nothing', 'd,r', 'c,r') + """
define service{
    use                     a-service
    host_name               srv
    service_description     web
    contacts                for-service,for-host,nothing
}
""")
        self.wait(6)
        self.downtime(self.service('web'), 10)
        self.wait(20)
        events = ['web DOWNTIMESTART', 'web DOWNTIMEEND']
        for name, messages in (('for-service', events), ('for-host', events), ('nothing', [])):
            self.assertEqual(messages, self.messages(name, clear=False), name)


class TestBlockedProblem(NotificationTest):
    """A problem that nobody got is tried again, until a contact gets it."""

    WEB = """
define service{
    use                     a-service
    host_name               srv
    service_description     web
    %s
}
"""

    def start_web(self, line='', at='09:00'):
        self.start(self.WEB % line, at)
        self.wait(6)
        return self.service('web')

    def test_problem_out_of_the_period_of_the_service(self):
        web = self.start_web('notification_period day', at='20:00')
        self.codes[web] = CRITICAL
        self.wait(12 * 60)  # 8:06
        self.assertEqual(('CRITICAL', 'HARD'), (web.state, web.state_type))
        self.assertEqual([], self.messages())
        self.wait(24 * 60)
        self.assertEqual([13 * 60], self.minutes())  # 9:00
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_problem_out_of_the_period_of_the_contact(self):
        web = self.start_web('contacts day-worker', at='20:00')
        self.codes[web] = CRITICAL
        self.wait(12 * 60)
        self.assertEqual([], self.messages('day-worker'))
        self.wait(60)
        self.assertEqual(['web CRITICAL'], self.messages('day-worker'))
        self.wait(24 * 60)
        self.assertEqual([], self.messages('day-worker'))

    def test_one_contact_is_enough(self):
        web = self.start_web('contacts admin,day-worker', at='20:00')
        self.codes[web] = CRITICAL
        self.wait(24 * 60)
        self.assertEqual(['web CRITICAL'], self.messages('admin', clear=False))
        self.assertEqual([], self.messages('day-worker'))

    def check_switch(self, line, off, on):
        web = self.start_web(line)
        self.command(off)
        self.codes[web] = CRITICAL
        self.wait(30)
        self.assertEqual([], self.messages())
        self.command(on)
        self.wait(6)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.assertEqual(1, web.current_notification_number)
        return web

    def test_notifications_disabled_everywhere(self):
        self.check_switch('', 'DISABLE_NOTIFICATIONS', 'ENABLE_NOTIFICATIONS')
        self.wait(24 * 60)
        self.assertEqual([], self.messages())

    def test_notifications_disabled_for_the_service(self):
        self.check_switch('', 'DISABLE_SVC_NOTIFICATIONS;srv;web',
                          'ENABLE_SVC_NOTIFICATIONS;srv;web')
        self.wait(24 * 60)
        self.assertEqual([], self.messages())

    def test_notifications_disabled_for_the_contact(self):
        self.check_switch('', 'DISABLE_CONTACT_SVC_NOTIFICATIONS;admin',
                          'ENABLE_CONTACT_SVC_NOTIFICATIONS;admin')
        self.wait(24 * 60)
        self.assertEqual([], self.messages())

    def test_long_interval(self):
        """No need to wait for the next reminder, and the reminders come at their pace"""
        self.check_switch('notification_interval 1440', 'DISABLE_NOTIFICATIONS',
                          'ENABLE_NOTIFICATIONS')
        self.wait(23 * 60 + 50)
        self.assertEqual([], self.messages())
        self.wait(10)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_results_do_not_repeat_the_notification(self):
        web = self.start_web('notification_interval 60')
        self.codes[web] = CRITICAL
        self.wait(200)
        self.assertEqual(['web CRITICAL'] * 4, self.messages('admin', clear=False))
        minutes = self.minutes()
        self.assertEqual([60, 60, 60], [b - a for (a, b) in zip(minutes, minutes[1:])])

    def test_downtime_of_the_host(self):
        web = self.start_web()
        self.downtime(self.host(), 60)
        self.codes[web] = CRITICAL
        self.wait(60)
        self.assertEqual(['srv DOWNTIMESTART'], self.messages())
        self.wait(10)
        self.assertEqual(['srv DOWNTIMEEND', 'web CRITICAL'], self.messages())
        self.wait(24 * 60)
        self.assertEqual([], self.messages())

    def test_problem_that_ends_with_the_downtime_of_the_host(self):
        """The last result was during the downtime: the next one decides"""
        web = self.start_web()
        self.downtime(self.host(), 60)
        self.codes[web] = CRITICAL
        self.wait(59)
        self.codes[web] = OK
        self.wait(60)
        self.assertEqual(['srv DOWNTIMESTART', 'srv DOWNTIMEEND'], self.messages())

    def check_host_down(self, line):
        web = self.start_web(line)
        self.codes[self.host()] = DOWN
        self.codes[web] = CRITICAL
        self.wait(30)
        self.assertEqual(['srv DOWN'], self.messages())
        self.assertEqual(('CRITICAL', 'HARD'), (web.state, web.state_type))
        self.codes[self.host()] = UP
        self.wait(12)
        self.assertEqual(['srv UP', 'web CRITICAL'], self.messages())
        self.wait(12 * 60)
        self.assertEqual([], self.messages())

    def test_host_down_with_one_notification(self):
        self.check_host_down('')

    def test_host_down_with_a_long_interval(self):
        self.check_host_down('notification_interval 1440')

    def test_service_that_comes_back_with_its_host(self):
        web = self.start_web('notification_interval 10')
        self.codes[self.host()] = DOWN
        self.codes[web] = CRITICAL
        self.wait(30)
        self.codes[self.host()] = UP
        self.codes[web] = OK
        self.wait(60)
        self.assertEqual(['srv DOWN', 'srv UP'], self.messages())

    def check_passive_service_after_the_host(self, line):
        """No result comes after the end of the block: do not wait for ever"""
        self.start("""
define service{
    use                     passive-service
    host_name               srv
    service_description     backup
    %s
}
""" % line)
        backup = self.service('backup')
        self.passive(backup, OK)
        self.wait(6)
        self.codes[self.host()] = DOWN
        self.wait(10)
        self.passive(backup, CRITICAL)
        self.wait(20)
        self.assertEqual(['srv DOWN'], self.messages())
        self.codes[self.host()] = UP
        self.wait(20)
        self.assertEqual(['srv UP'], self.messages())
        self.wait(20)
        self.assertEqual(['backup CRITICAL'], self.messages())
        self.passive(backup, CRITICAL)
        self.wait(20 * 60)
        self.assertEqual([], self.messages())

    def test_passive_service_after_the_host(self):
        self.check_passive_service_after_the_host('')

    def test_passive_service_after_the_host_with_a_long_interval(self):
        self.check_passive_service_after_the_host('notification_interval 1440')

    def test_service_in_flexible_downtime(self):
        web = self.start_web()
        now = time.time()
        self.command('SCHEDULE_SVC_DOWNTIME;srv;web;%d;%d;0;0;3600;admin;work' % (now, now + 7200))
        self.codes[web] = CRITICAL
        self.wait(60)
        self.assertEqual(['web DOWNTIMESTART'], self.messages())
        self.wait(20)
        self.assertEqual(['web DOWNTIMEEND', 'web CRITICAL'], self.messages())

    def test_expired_acknowledgement(self):
        """Acknowledged before anybody got it"""
        web = self.start_web()
        self.command('DISABLE_NOTIFICATIONS')
        self.codes[web] = CRITICAL
        self.wait(20)
        self.command('ACKNOWLEDGE_SVC_PROBLEM_EXPIRE;srv;web;2;0;0;%d;admin;seen'
                     % (time.time() + 3600))
        self.command('ENABLE_NOTIFICATIONS')
        self.wait(55)
        self.assertEqual([], self.messages())
        self.wait(12)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_delayed_notification(self):
        """DELAY_SVC_NOTIFICATION is stronger than a new result"""
        web = self.start_web()
        self.command('DISABLE_NOTIFICATIONS')
        self.codes[web] = CRITICAL
        self.wait(20)
        self.command('DELAY_SVC_NOTIFICATION;srv;web;%d' % (time.time() + 3600))
        self.command('ENABLE_NOTIFICATIONS')
        self.wait(55)
        self.assertEqual([], self.messages())
        self.wait(10)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_first_notification_delay(self):
        web = self.start_web('first_notification_delay 30')
        self.codes[web] = CRITICAL
        self.wait(30)
        self.assertEqual([], self.messages())
        self.wait(10)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.wait(24 * 60)
        self.assertEqual([], self.messages())

    def test_first_notification_delay_counts_from_the_hard_state(self):
        """It counted from the last failure of another severity, if there was one"""
        web = self.start_web('max_check_attempts 4\n retry_interval 5\n first_notification_delay 30')
        for codes in ([CRITICAL] * 4, [WARNING, CRITICAL, CRITICAL, CRITICAL],
                      [WARNING, WARNING, WARNING, CRITICAL], [WARNING, UNKNOWN, CRITICAL, WARNING]):
            for code in codes:
                self.codes[web] = code
                before = web.last_chk
                while web.last_chk == before:
                    self.wait(1)
            hard_at = self.minute
            self.assertEqual('HARD', web.state_type)
            # Each result says it again: the delay does not change
            self.wait(40)
            self.assertEqual([hard_at + 30], self.minutes())
            self.codes[web] = OK
            self.wait(20)
            self.messages()

    def check_delay_of_a_problem_told_again(self, line, delay, codes):
        """The first message leaves after the delay, then each result is told"""
        web = self.start_web('%s\n max_check_attempts 1\n first_notification_delay %d'
                             % (line, delay))
        self.codes[web] = CRITICAL
        while web.state != 'CRITICAL':
            self.wait(1)
        start = self.minute
        for code in codes:
            self.codes[web] = code
            self.wait(5)
        self.assertEqual([delay] + [minute for minute in range(5, 31, 5) if minute > delay],
                         [minute - start for minute in self.minutes()])
        self.codes[web] = OK
        self.wait(10)
        self.assertEqual('web OK', self.messages()[-1])

    def test_delay_of_a_volatile_service(self):
        for delay in (1, 5, 10, 12):
            self.check_delay_of_a_problem_told_again('is_volatile 1', delay, [CRITICAL] * 6)

    def test_delay_of_a_problem_that_changes(self):
        for delay in (1, 5, 10, 12):
            self.check_delay_of_a_problem_told_again('', delay, [WARNING, CRITICAL] * 3)

    def test_custom_notification_before_the_problem(self):
        """Its number (option 4) is not the one of a problem that comes later"""
        for attempts in (1, 2):
            web = self.start_web('first_notification_delay 30\n max_check_attempts %d' % attempts)
            self.command('SEND_CUSTOM_SVC_NOTIFICATION;srv;web;4;admin;hello')
            self.wait(1)
            self.assertEqual(['web CUSTOM'], self.messages())
            self.assertEqual(1, web.current_notification_number)
            self.codes[web] = CRITICAL
            self.wait(20)
            self.assertEqual([], self.messages())
            self.command('SEND_CUSTOM_SVC_NOTIFICATION;srv;web;4;admin;hello')
            self.wait(20)
            self.assertEqual(['web CUSTOM', 'web CRITICAL'], self.messages())
            self.assertEqual(2, web.current_notification_number)

    def test_first_notification_delay_without_period(self):
        self.start("""
define host{
    use                         a-host
    host_name                   web
    notification_period         null
    first_notification_delay    30
}
""")
        web = self.host('web')
        self.assertIsNone(web.notification_period)
        self.wait(6)
        self.codes[web] = DOWN
        self.wait(20)
        self.assertEqual('HARD', web.state_type)
        self.assertEqual([], self.messages())
        self.wait(20)
        self.assertEqual(['web DOWN'], self.messages())


class TestEndOfTheBlock(NotificationTest):
    """After a block, a problem is told from a result that comes after it.

    The services with active checks wait for the next one, whatever the intervals are: the
    last result may come from what blocked the problem.
    """

    CHECK_INTERVALS = (1, 5, 60, 1440)
    NOTIFICATION_INTERVALS = (0, 60, 1440)
    SERVICE = """
define service{
    use                     a-service
    host_name               srv
    service_description     %s
    max_check_attempts      1
    check_interval          %d
    notification_interval   %d
    %s
}
"""
    MASTER = """
define service{
    use                     a-service
    host_name               srv
    service_description     database
    contacts                day-worker
    notification_options    n
}
"""

    def check_all_intervals(self, start, end, line='', objects=''):
        """The block lasts 30 minutes, all the services have a failing result in it.

        They are checked at the same minute, so the last result before a block can be the only
        one of the day. Half of them are repaired before the end of the block.
        """
        names = {}
        for check_interval in self.CHECK_INTERVALS:
            for interval in self.NOTIFICATION_INTERVALS:
                for kind in ('repaired', 'broken'):
                    name = '%s-%d-%d' % (kind, check_interval, interval)
                    names[name] = (kind, check_interval, interval)
                    objects += self.SERVICE % (name, check_interval, interval, line)
        self.start(objects)
        self.wait(1435, step=5)  # 8:55
        self.assertEqual([], self.sent)
        start()
        for name in names:
            self.codes[self.service(name)] = CRITICAL
        self.wait(20)  # 9:15
        for name, (kind, _, _) in names.items():
            self.assertEqual(('CRITICAL', 'HARD'),
                             (self.service(name).state, self.service(name).state_type), name)
            if kind == 'repaired':
                self.codes[self.service(name)] = OK
        self.wait(10)
        end()
        end_of_block = self.minute
        self.wait(60)
        self.wait(24 * 60, step=5)
        for name, (kind, check_interval, interval) in names.items():
            minutes = [minute for (minute, _, message) in self.sent
                       if message == name + ' CRITICAL']
            if kind == 'repaired':
                self.assertEqual([], minutes, name)
                continue
            self.assertTrue(minutes, name)
            # A result that comes just after the end may come from a check launched before
            self.assertIn(minutes[0] - end_of_block, range(0, 2 * check_interval + 6), name)
            for (previous, minute) in zip(minutes, minutes[1:]):
                self.assertIn(minute - previous - interval, range(0, 5), name)
            if interval == 0:
                self.assertEqual(1, len(minutes), name)
            else:
                self.assertGreater(minutes[-1] + interval + 5, self.minute, name)

    def switch(self, line):
        return lambda: self.command(line)

    def test_downtime_of_the_service(self):
        def start():
            for service in self.sched.services:
                self.downtime(service, 30)
        self.check_all_intervals(start, lambda: None)

    def test_downtime_of_the_host(self):
        self.check_all_intervals(lambda: self.downtime(self.host(), 30), lambda: None)

    def set_code(self, item, code):
        """Its next check has this result at once"""
        self.codes[item] = code
        item.schedule(force_time=time.time())
        self.one_loop()

    def test_host_down(self):
        self.check_all_intervals(lambda: self.set_code(self.host(), DOWN),
                                 lambda: self.set_code(self.host(), UP))

    def test_dependency(self):
        """The master service fails"""
        self.check_all_intervals(lambda: self.set_code(self.service('database'), CRITICAL),
                                 lambda: self.set_code(self.service('database'), OK),
                                 'service_dependencies srv,database', self.MASTER)

    def test_notifications_disabled(self):
        self.check_all_intervals(self.switch('DISABLE_NOTIFICATIONS'),
                                 self.switch('ENABLE_NOTIFICATIONS'))

    def test_host_behind_another_one(self):
        hosts = """
define host{
    use                     a-host
    host_name               %s
    parents                 srv
    notification_options    d,r
    max_check_attempts      1
    check_interval          %d
    notification_interval   %d
}
"""
        names = [(kind, interval) for kind in ('repaired', 'broken') for interval in (0, 1440)]
        self.start(''.join(hosts % ('%s-%d' % name, 60, name[1]) for name in names))
        self.wait(60)
        for host in self.sched.hosts:
            self.codes[host] = DOWN
        self.wait(65)
        self.assertEqual(['srv DOWN'], self.messages())
        for host in self.sched.hosts:
            self.assertEqual(('HARD', 'DOWN' if host is self.host() else 'UNREACHABLE'),
                             (host.state_type, host.state))
            if not host.get_name().startswith('broken'):
                self.codes[host] = UP
        self.wait(70)
        self.assertEqual(['broken-0 DOWN', 'broken-1440 DOWN', 'srv UP'],
                         sorted(self.messages()))

    def start_web(self, check_interval, interval, line=''):
        self.start(self.SERVICE % ('web', check_interval, interval, line))
        self.wait(6)
        return self.service('web')

    def wait_for(self, state, item):
        while item.state != state:
            self.wait(1)

    def check_block_before_the_message(self, line, interval):
        """The host is down for a few minutes, before the time of the message"""
        web = self.start_web(60, interval, line)
        self.codes[web] = CRITICAL
        self.codes[self.host()] = DOWN
        self.wait_for('CRITICAL', web)
        self.wait(5)
        self.codes[self.host()] = self.codes[web] = OK
        self.wait(120)
        self.assertEqual(['srv DOWN', 'srv UP'], self.messages())

    def test_host_down_during_the_first_delay(self):
        self.check_block_before_the_message('first_notification_delay 30', 0)

    def test_host_down_out_of_the_period(self):
        """The check ran during the night, the message must leave in the morning"""
        web = self.start_web(720, 1440, 'notification_period day')
        self.wait(10 * 60)
        self.codes[web] = CRITICAL
        self.codes[self.host()] = DOWN
        self.wait_for('CRITICAL', web)
        self.wait(5)
        self.codes[self.host()] = self.codes[web] = OK
        self.wait(24 * 60, step=5)
        self.assertEqual(['srv DOWN', 'srv UP'], self.messages())

    def test_repaired_in_a_downtime_before_a_reminder(self):
        """Hourly check: no result came during the downtime"""
        for name in ('web', 'srv'):
            web = self.start_web(60, 50)
            self.codes[web] = CRITICAL
            self.wait_for('CRITICAL', web)
            self.wait(10)
            self.assertEqual(['web CRITICAL'], self.messages())
            self.downtime(web if name == 'web' else web.host, 30)
            self.codes[web] = OK
            self.wait(120)
            self.assertEqual([name + ' DOWNTIMESTART', name + ' DOWNTIMEEND', 'web OK'],
                             self.messages())

    def test_delayed_by_a_command(self):
        """The delay ends before the next result, that says that everything is fine"""
        web = self.start_web(60, 0)
        self.codes[web] = CRITICAL
        self.downtime(web, 90)
        self.wait_for('CRITICAL', web)
        self.wait(3)
        self.command('DELAY_SVC_NOTIFICATION;srv;web;%d' % (time.time() + 45 * 60))
        self.codes[web] = OK
        for downtime in web.downtimes:
            self.command('DEL_SVC_DOWNTIME;%d' % downtime.id)
        self.wait(120)
        self.assertNotIn('web CRITICAL', self.messages())

    def test_check_launched_before_the_end(self):
        """The timeout of a check of the host that was down comes after the return of the host"""
        for poller_clock in (0, -3600, 3600):
            with self.subTest(poller_clock=poller_clock):
                self.check_check_launched_before_the_end(poller_clock)

    def check_check_launched_before_the_end(self, poller_clock):
        web = self.start_web(5, 0)
        self.poller_clock = poller_clock
        host = self.host()
        self.codes[host] = DOWN
        self.codes[web] = CRITICAL
        self.wait(30)
        self.assertEqual(['srv DOWN'], self.messages())
        check = web.get_checks_in_progress()[0]
        check.t_to_go = time.time()
        check = self.sched.get_to_run_checks(True, False, worker_name='slow')[0]
        check.check_time = time.time() + poller_clock
        self.codes[host] = self.codes[web] = OK
        self.wait_for('UP', host)
        check.exit_status = CRITICAL
        check.get_outputs('timeout', 9000)
        check.status = 'done'
        self.sched.waiting_results.append(check)
        self.wait(1)
        self.assertEqual('CRITICAL', web.state)
        self.wait(20)
        self.assertEqual(['srv UP'], self.messages())

    def test_check_launched_after_the_end(self):
        """The daily check fails just after the return of the host: it is told at once"""
        for poller_clock in (0, -10, -300, -3600, 3600):
            with self.subTest(poller_clock=poller_clock):
                web = self.start_web(1440, 0)
                self.poller_clock = poller_clock
                self.codes[self.host()] = DOWN
                self.wait_for('DOWN', self.host())
                self.wait(10)
                self.codes[self.host()] = UP
                self.wait_for('UP', self.host())
                self.wait(1)
                self.codes[web] = CRITICAL
                web.schedule(force_time=time.time())
                self.wait(1)
                self.assertEqual(['srv DOWN', 'srv UP', 'web CRITICAL'], self.messages())

    def test_host_never_down(self):
        """New installation: the first check of the host is not its return"""
        web = self.start_web(5, 0)
        self.poller_clock = -3600
        self.wait(20)
        self.codes[web] = CRITICAL
        self.wait_for('CRITICAL', web)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_restart_during_the_check(self):
        """Its result is lost: wait for the next one, but not for the one of the next day"""
        for (check_interval, told) in ((20, set()), (1440, {'web CRITICAL'})):
            self.start(self.SERVICE % ('web', check_interval, 10, ''))
            self.wait(1440, step=5)
            web = self.service('web')
            self.codes[web] = CRITICAL
            self.downtime(web, 5)
            web.next_chk = web.get_checks_in_progress()[0].t_to_go = time.time()
            self.wait(10)
            self.assertEqual('CRITICAL', web.state)
            self.messages()
            self.codes[web] = OK
            check = web.get_checks_in_progress()[0]
            launched = web.next_chk = check.t_to_go = time.time()
            taken = self.sched.get_to_run_checks(True, False, worker_name='poller')
            self.assertEqual([check.id], [c.id for c in taken])
            time.sleep(1)
            self.restart()
            web = self.service('web')
            self.assertEqual(int(launched) + check_interval * 60,
                             web.get_checks_in_progress()[0].t_to_go)
            self.wait(35)
            self.assertEqual(told, set(self.messages()))

    def test_no_check_to_come(self):
        """Nothing else can say that the problem is over: do not wait more than 30 minutes"""
        def stop_poller():
            get_to_run_checks = self.sched.get_to_run_checks
            self.sched.get_to_run_checks = lambda *args, **kwargs: \
                [] if args[0] else get_to_run_checks(*args, **kwargs)

        for (line, stop, limit) in (
                ('', self.switch('DISABLE_SVC_CHECK;srv;web'), 35),
                ('check_period day', lambda: None, 35),
                # The next check is late: 30 minutes after its time
                ('', stop_poller, 45)):
            at = '17:00' if 'day' in line else '09:00'
            self.start(self.SERVICE % ('web', 30, 1440, line), at)
            self.wait(6)
            web = self.service('web')
            self.codes[web] = CRITICAL
            self.downtime(web, 60)
            self.wait(55)
            self.assertEqual('CRITICAL', web.state)
            self.messages()
            stop()
            self.wait(limit - 4)
            self.assertNotIn('web CRITICAL', self.messages(clear=False), line)
            self.wait(15)
            self.assertIn('web CRITICAL', self.messages(), line)


class TestShortBlocks(NotificationTest):
    """The host often loses one ping. The wait without a planned check is not restarted each time:
    the time without any block between the losses counts."""

    HOST = """
define host{
    use                     a-host
    host_name               flaky
    check_interval          1
    max_check_attempts      %d
    contacts                day-worker
}
"""
    SERVICE = """
define service{
    use                     passive-service
    host_name               flaky
    service_description     %s
    notification_interval   %d
    %s
}
"""

    def lose_pings(self, minutes, every, services=()):
        """The host fails one check from time to time

        :param int every: minutes between two losses, 0 for none
        :param services: these ones give a CRITICAL result during the first loss
        """
        host = self.host('flaky')
        for minute in range(1, minutes + 1):
            lost = every and minute % every == 0
            self.codes[host] = DOWN if lost else UP
            host.schedule(force_time=time.time())  # exactly each minute
            self.wait(1)
            self.assertEqual('DOWN' if lost else 'UP', host.state)
            if services and lost:
                for service in services:
                    self.passive(service, CRITICAL)
                self.one_loop()
                self.assertEqual({'CRITICAL'}, {service.state for service in services})
                services = ()
        self.codes[host] = UP

    def get_minutes(self, name):
        return [minute for (minute, _, message) in self.sent if message == name + ' CRITICAL']

    def test_problem_found_during_a_loss(self):
        """Nobody knows it yet: it is told after 30 minutes without any block"""
        for (attempts, every) in ((1, 4), (1, 15), (3, 25), (3, 31), (3, 35), (1, 60)):
            intervals = (0, 60, 1440)
            self.start(self.HOST % attempts + ''.join(
                self.SERVICE % ('backup-%d' % interval, interval, '') for interval in intervals))
            services = [self.service('backup-%d' % interval, 'flaky') for interval in intervals]
            self.wait(5)
            for service in services:
                self.passive(service, OK)
            self.wait(5)
            self.lose_pings(4 * 60, every, services)
            for (service, interval) in zip(services, intervals):
                minutes = self.get_minutes(service.get_name())
                self.assertTrue(minutes, (attempts, every, interval))
                # One minute is lost each time
                waited = [minute for minute in range(every, minutes[0] - 10) if minute % every]
                self.assertIn(len(waited), range(29, 33), (attempts, every, interval))
                if interval != 60:
                    self.assertEqual(1, len(minutes))

    def test_reminders(self):
        """The problem was told when the host was UP"""
        for every in (4, 15, 31, 35):
            self.start(self.HOST % 3 + self.SERVICE % ('backup', 60, '') +
                       self.SERVICE % ('daily', 1440, ''))
            services = [self.service(name, 'flaky') for name in ('backup', 'daily')]
            self.wait(5)
            for code in (OK, CRITICAL):
                for service in services:
                    self.passive(service, code)
                self.wait(1)
            self.lose_pings(25 * 60, every)
            for name, interval in (('backup', 60), ('daily', 1440)):
                minutes = self.get_minutes(name)
                self.assertEqual(7, minutes[0])
                for (previous, minute) in zip(minutes, minutes[1:]):
                    # 30 minutes without any block, and the losses between them
                    self.assertIn(minute - previous - interval, range(0, 45), (name, every))
                self.assertGreater(minutes[-1] + interval + 45, self.minute, (name, every))

    def test_reminders_with_a_planned_check(self):
        """They wait for its result: a service that is rarely checked has one for each check"""
        for every in (0, 15):
            self.start(self.HOST % 3 + self.SERVICE % ('web', 60, """
    active_checks_enabled   1
    check_interval          240"""))
            web = self.service('web', 'flaky')
            self.codes[web] = CRITICAL
            web.schedule(force_time=time.time())
            self.wait(5)
            self.assertEqual(1, len(self.get_minutes('web')))
            self.lose_pings(24 * 60, every)
            self.assertIn(len(self.get_minutes('web')), (6, 7) if every else (24, 25), every)

    def test_active_service_out_of_its_check_period(self):
        """Told in the afternoon, and it stays CRITICAL during the night"""
        for every in (0, 15, 30):
            self.start(self.HOST % 3 + self.SERVICE % ('web', 60, """
    active_checks_enabled   1
    check_interval          5
    check_period            day"""), at='16:00')
            self.wait(10)
            web = self.service('web', 'flaky')
            self.codes[web] = CRITICAL
            self.lose_pings(24 * 60, every)
            night = [minute for minute in self.get_minutes('web')
                     if 3 * 60 < minute < 17 * 60]
            self.assertGreaterEqual(len(night), 9 if every else 13, every)

    def test_long_block_after_a_short_one(self):
        """The wait after a lost ping is over since hours: after a real failure of the host,
        there is a new one. A passive service has the time to say that it works again."""
        self.start(self.HOST % 3 + self.SERVICE % ('backup', 240, ''))
        backup = self.service('backup', 'flaky')
        self.wait(5)
        for code in (OK, CRITICAL):
            self.passive(backup, code)
            self.wait(1)
        self.lose_pings(180, 20)
        host = self.host('flaky')
        self.codes[host] = DOWN
        self.wait(100)
        self.codes[host] = UP
        self.wait(25)
        self.assertEqual([7], self.get_minutes('backup'))
        self.wait(10)
        self.assertEqual(2, len(self.get_minutes('backup')))

    def test_poller_lost(self):
        """An active check is planned, but nothing comes: 30 minutes after its time"""
        self.start(self.HOST % 3 + self.SERVICE % ('web', 0, """
    active_checks_enabled   1
    check_interval          20"""))
        self.wait(25)
        web = self.service('web', 'flaky')
        self.codes[web] = CRITICAL
        self.downtime(web, 20)
        while web.state != 'CRITICAL':
            self.wait(1)
        self.wait(1)
        self.codes[web] = OK
        check, = web.get_checks_in_progress()
        planned = self.minute + int(check.t_to_go - time.time()) // 60
        check.poller_tag = 'lost'
        self.lose_pings(120, 15)
        minute, = self.get_minutes('web')
        self.assertIn(minute - planned, range(29, 34))

    def test_restart(self):
        """The time already waited is in the retention"""
        self.start(self.HOST % 3 + self.SERVICE % ('backup', 0, ''))
        backup = self.service('backup', 'flaky')
        self.wait(5)
        self.passive(backup, OK)
        self.wait(5)
        self.lose_pings(40, 20, [backup])
        self.assertEqual([], self.get_minutes('backup'))
        self.restart()
        self.wait(15)
        self.assertEqual(1, len(self.get_minutes('backup')))

    def test_retention_of_an_older_version(self):
        self.start(self.HOST % 3)
        state = Notification('PROBLEM', ref=self.host('flaky')).__getstate__()
        del state['free_since'], state['free_time']
        notification = Notification.__new__(Notification)
        notification.__setstate__(state)
        self.assertEqual((0, 0), (notification.free_since, notification.free_time))

    def test_volatile_service(self):
        """All its results come during a loss, and each of them is another problem"""
        self.start(self.HOST % 3 + self.SERVICE % ('backup', 0, 'is_volatile 1'))
        backup = self.service('backup', 'flaky')
        self.wait(5)
        self.passive(backup, OK)
        self.wait(5)
        for _ in range(8):
            self.lose_pings(15, 15, [backup])
        self.assertEqual(2, len(self.get_minutes('backup')))


class TestEndOfTheDowntime(NotificationTest):
    """The downtime of the item: its problem is told at the next result, whatever the interval
    of the reminders is. But only once: a passive result can come after the message."""

    def check_messages(self, name):
        for (interval, reminders) in ((1440, [0]), (60, [0, 60, 120, 180])):
            self.start("""
define service{
    use                     passive-service
    host_name               srv
    service_description     web
    max_check_attempts      1
    notification_interval   %d
}
define host{
    use                     a-host
    host_name               passive
    active_checks_enabled   0
    max_check_attempts      1
    notification_interval   %d
}
""" % (interval, interval))
            self.wait(9)
            item = self.service('web') if name == 'web CRITICAL' else self.host('passive')
            self.downtime(item, 30)
            self.wait(10)
            self.passive(item, CRITICAL)
            self.wait(60)  # The downtime ended 40 minutes ago
            first, = [minute for (minute, _, message) in self.sent if message == name]
            self.assertIn(first, range(68, 73))
            self.passive(item, CRITICAL)
            self.wait(200)
            minutes = [minute for (minute, _, message) in self.sent if message == name]
            self.assertEqual([first + reminder for reminder in reminders], minutes)

    def test_passive_service(self):
        self.check_messages('web CRITICAL')

    def test_passive_host(self):
        self.check_messages('passive DOWN')

    def test_result_before_the_message(self):
        """Like before: this result tells the problem at once"""
        self.start("""
define service{
    use                     passive-service
    host_name               srv
    service_description     web
    max_check_attempts      1
    notification_interval   1440
}
""")
        web = self.service('web')
        self.wait(9)
        self.passive(web, CRITICAL)
        self.wait(1)
        self.downtime(web, 30)
        self.wait(40)
        self.assertEqual(['web CRITICAL', 'web DOWNTIMESTART', 'web DOWNTIMEEND'],
                         self.messages())
        self.passive(web, CRITICAL)
        self.wait(1)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.passive(web, CRITICAL)
        self.wait(60)
        self.assertEqual([], self.messages())


class TestOneNotification(NotificationTest):
    """notification_interval 0: one message by problem, but one for each problem."""

    WEB = """
define service{
    use                     a-service
    host_name               srv
    service_description     web
    %s
}
"""

    def start_problem(self, line='', at='09:00'):
        self.start(self.WEB % line, at)
        self.wait(6)
        web = self.service('web')
        self.codes[web] = CRITICAL
        self.wait(10)
        self.assertEqual(['web CRITICAL'], self.messages())
        return web

    def check_second_problem(self, web):
        self.codes[web] = CRITICAL
        self.wait(10)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.assertEqual(1, web.current_notification_number)
        self.codes[web] = OK
        self.wait(10)
        self.assertEqual(['web OK'], self.messages())

    def test_recovery_in_a_downtime(self):
        for name in ('web', 'srv'):
            web = self.start_problem()
            self.downtime(web if name == 'web' else web.host, 30)
            self.codes[web] = OK
            self.wait(40)
            self.assertEqual([name + ' DOWNTIMESTART', name + ' DOWNTIMEEND'], self.messages())
            self.check_second_problem(web)

    def test_recovery_of_a_host_in_a_downtime(self):
        self.start('')
        self.wait(6)
        srv = self.host()
        self.codes[srv] = DOWN
        self.wait(10)
        self.assertEqual(['srv DOWN'], self.messages())
        self.downtime(srv, 30)
        self.codes[srv] = UP
        self.wait(40)
        self.messages()
        self.codes[srv] = DOWN
        self.wait(10)
        self.assertEqual(['srv DOWN'], self.messages())

    def test_recovery_with_the_notifications_disabled(self):
        web = self.start_problem()
        self.command('DISABLE_NOTIFICATIONS')
        self.codes[web] = OK
        self.wait(10)
        self.command('ENABLE_NOTIFICATIONS')
        self.wait(10)
        self.assertEqual([], self.messages())
        self.check_second_problem(web)

    def test_recovery_out_of_the_period(self):
        """It is told at the start of the period, like with an interval"""
        web = self.start_problem('notification_period day', at='17:30')
        self.codes[web] = OK
        self.wait(10)
        self.assertEqual(['web OK'], self.messages())
        self.wait(20)
        self.codes[web] = CRITICAL
        self.wait(10)
        self.assertEqual('HARD', web.state_type)
        self.assertEqual([], self.messages())
        self.codes[web] = OK
        self.wait(16 * 60)
        self.assertEqual([], self.messages())
        self.check_second_problem(web)

    def test_recovery_told_the_next_day(self):
        web = self.start_problem('notification_period day', at='17:40')
        self.wait(10)
        self.codes[web] = OK
        self.wait(14 * 60)
        self.assertEqual([], self.messages())
        self.wait(2 * 60)
        self.assertEqual(['web OK'], self.messages())
        self.check_second_problem(web)

    def test_new_failure_when_the_recovery_is_told(self):
        """The recovery of the night is not told while the service fails again"""
        web = self.start_problem('notification_period day', at='17:40')
        self.wait(10)
        self.codes[web] = OK
        self.wait(20)
        self.command('CHANGE_MAX_SVC_CHECK_ATTEMPTS;srv;web;50')
        self.wait(15 * 60 + 5 - self.minute)  # 8:45
        self.codes[web] = CRITICAL
        self.wait(30)
        self.assertEqual(('CRITICAL', 'SOFT'), (web.state, web.state_type))
        self.assertEqual([], self.messages())
        self.codes[web] = OK
        self.wait(10)
        self.assertEqual(['web OK'], self.messages())

    def test_new_problem_before_the_recovery_is_told(self):
        """The recovery is then for all those who were told one of the problems"""
        web = self.start_problem('notification_period day', at='17:40')
        self.wait(10)
        self.codes[web] = OK
        self.wait(20)
        self.codes[web] = CRITICAL
        self.wait(20)
        self.assertEqual([], self.messages())
        self.codes[web] = OK
        self.wait(16 * 60)
        self.assertEqual(['web OK'], self.messages())

    def test_retention_of_an_older_version(self):
        """The contacts were not forgotten at a recovery that was not notified"""
        self.start(self.WEB % '')
        self.wait(6)
        self.service('web').notified_contacts.add(self.sched.contacts.find_by_name('admin'))
        self.restart()
        self.check_second_problem(self.service('web'))

    def test_warning_then_critical(self):
        self.start(self.WEB % '')
        self.wait(6)
        web = self.service('web')
        for code in (WARNING, CRITICAL, WARNING):
            self.codes[web] = code
            self.wait(60)
        self.assertEqual(['web WARNING', 'web CRITICAL', 'web WARNING'], self.messages())
        self.codes[web] = OK
        self.wait(60)
        self.assertEqual(['web OK'], self.messages())

    def test_unknown_is_not_another_problem(self):
        web = self.start_problem()
        for code in (UNKNOWN, CRITICAL):
            self.codes[web] = code
            self.wait(30)
        self.assertEqual([], self.messages())

    def test_acknowledged_warning_then_critical(self):
        """The acknowledgement goes away with the change of state, unless it is sticky"""
        for sticky in (1, 2):
            self.start(self.WEB % '')
            self.wait(6)
            web = self.service('web')
            self.codes[web] = WARNING
            self.wait(10)
            self.command('ACKNOWLEDGE_SVC_PROBLEM;srv;web;%d;0;0;admin;seen' % sticky)
            self.codes[web] = CRITICAL
            self.wait(60)
            self.assertEqual(['web WARNING', 'web CRITICAL'][:3 - sticky], self.messages())

    def test_volatile(self):
        """Each problem of a volatile service is a new one, like in Nagios"""
        self.start(self.WEB % 'is_volatile 1')
        self.wait(6)
        web = self.service('web')
        self.codes[web] = CRITICAL
        self.wait(22)
        messages = self.messages()
        self.assertEqual({'web CRITICAL'}, set(messages))
        self.assertIn(len(messages), (4, 5))
        self.codes[web] = OK
        self.wait(10)
        self.assertEqual(['web OK'], self.messages())

    def test_downtime_after_the_notification(self):
        web = self.start_problem()
        self.downtime(web, 30)
        self.wait(120)
        self.assertEqual(['web DOWNTIMESTART', 'web DOWNTIMEEND'], self.messages())

    def test_restart(self):
        self.start_problem()
        self.restart()
        self.wait(120)
        self.assertEqual([], self.messages())
        self.codes[self.service('web')] = OK
        self.wait(10)
        self.assertEqual(['web OK'], self.messages())

    def test_restart_during_the_sending(self):
        """Nobody will ever say if this message left: twice is better than never"""
        self.start(self.WEB % '')
        self.wait(6)
        self.codes[self.service('web')] = CRITICAL
        get_to_run_checks = self.sched.get_to_run_checks
        taken = []

        def lose_the_results(do_checks, do_actions, **kwargs):
            res = get_to_run_checks(do_checks, do_actions, **kwargs)
            if do_actions:
                taken.extend(res)
                return []
            return res

        self.sched.get_to_run_checks = lose_the_results
        while not taken:
            self.wait(1)
        self.restart()
        self.wait(4)
        self.assertEqual([], self.messages())
        self.wait(3)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.wait(120)
        self.assertEqual([], self.messages())

    def test_restart_before_the_notification(self):
        self.start(self.WEB % 'notification_period day', at='20:00')
        self.wait(6)
        self.codes[self.service('web')] = CRITICAL
        self.wait(30)
        self.restart()
        self.wait(14 * 60)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.restart()
        self.wait(60)
        self.assertEqual([], self.messages())

    def test_no_more_interval(self):
        """The interval was 30 when the notification left"""
        self.start_problem('notification_interval 30')
        self.restart('notification_interval 30', '')
        self.wait(120)
        self.assertEqual([], self.messages())

    def test_new_interval(self):
        """The interval was 0 when the notification left"""
        self.start_problem()
        self.restart('a-service', 'a-service\n notification_interval 30')
        self.wait(35)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.wait(60)
        self.assertEqual(['web CRITICAL'] * 2, self.messages())

    def test_time_based_escalation(self):
        """The only message is for the contacts of the service, whenever it leaves"""
        self.start("""
define escalation{
    escalation_name         manager
    first_notification_time 60
    last_notification_time  0
    contacts                day-worker
}
""" + self.WEB % 'escalations manager')
        self.wait(6)
        self.command('DISABLE_NOTIFICATIONS')
        self.codes[self.service('web')] = CRITICAL
        self.wait(120)
        self.command('ENABLE_NOTIFICATIONS')
        self.wait(10)
        self.assertEqual([], self.messages('day-worker', clear=False))
        self.assertEqual(['web CRITICAL'], self.messages())


class TestFirstResult(NotificationTest):
    """The first result of an object counts like the other ones"""

    OBJECTS = """
define service{
    use                     %s
    host_name               srv
    service_description     backup
    max_check_attempts      %d
    %s
}
"""

    def start_backup(self, attempts, use='passive-service', line=''):
        self.start(self.OBJECTS % (use, attempts, line))
        return self.service('backup')

    def check_state(self, item, attempt, state_type):
        self.assertEqual(('CRITICAL', state_type, attempt),
                         (item.state, item.state_type, item.attempt))

    def test_passive_service(self):
        backup = self.start_backup(1)
        self.wait(6)
        self.passive(backup, CRITICAL)
        self.wait(24 * 60)
        self.check_state(backup, 1, 'HARD')
        self.assertEqual(['backup CRITICAL'], self.messages())

    def test_two_attempts(self):
        backup = self.start_backup(2)
        self.wait(6)
        self.passive(backup, CRITICAL)
        self.wait(60)
        self.check_state(backup, 1, 'SOFT')
        self.assertEqual([], self.messages())
        self.passive(backup, CRITICAL)
        self.wait(1)
        self.check_state(backup, 2, 'HARD')
        self.assertEqual(['backup CRITICAL'], self.messages())

    def test_active_service(self):
        backup = self.start_backup(1, 'a-service')
        self.codes[backup] = CRITICAL
        while backup.state == 'PENDING':
            self.assertEqual([], self.messages())
            self.wait(1)
        self.check_state(backup, 1, 'HARD')
        self.wait(1)
        self.assertEqual(['backup CRITICAL'], self.messages())

    def test_passive_host(self):
        self.start("""
define host{
    use                     a-host
    host_name               remote
    active_checks_enabled   0
    max_check_attempts      1
}
""")
        remote = self.host('remote')
        self.wait(6)
        self.command('PROCESS_HOST_CHECK_RESULT;remote;%d;passive' % DOWN)
        self.wait(60)
        self.assertEqual(('DOWN', 'HARD', 1), (remote.state, remote.state_type, remote.attempt))
        self.assertEqual(['remote DOWN'], self.messages())

    def test_flexible_downtime(self):
        backup = self.start_backup(1)
        self.wait(6)
        now = time.time()
        self.command('SCHEDULE_SVC_DOWNTIME;srv;backup;%d;%d;0;0;600;admin;work'
                     % (now, now + 7200))
        self.passive(backup, CRITICAL)
        self.wait(8)
        self.assertEqual(['backup DOWNTIMESTART'], self.messages())

    def test_nothing_received(self):
        """A new passive object is late after freshness_threshold, not at once"""
        backup = self.start_backup(1, line='check_freshness 1\n freshness_threshold 7200')
        self.codes[backup] = CRITICAL  # what check_command says
        self.wait(60)
        self.assertEqual('PENDING', backup.state)
        self.restart()
        self.wait(55)
        backup = self.service('backup')
        self.assertEqual('PENDING', backup.state)
        self.assertEqual([], self.messages())
        self.wait(10)
        self.check_state(backup, 1, 'HARD')
        self.assertEqual(['backup CRITICAL'], self.messages())

    def test_host_without_any_result(self):
        """Nothing says that it is down"""
        self.start("""
define host{
    use                     a-host
    host_name               remote
    active_checks_enabled   0
}
define service{
    use                     a-service
    host_name               remote
    service_description     web
}
""")
        web = self.service('web', 'remote')
        self.wait(6)
        self.codes[web] = CRITICAL
        self.wait(12)
        self.assertEqual('PENDING', web.host.state)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_host_down_from_the_start(self):
        """Its first check comes after the one of its service"""
        self.start("""
define host{
    use                     a-host
    host_name               remote
}
define service{
    use                     a-service
    host_name               remote
    service_description     web
    max_check_attempts      1
}
""")
        web = self.service('web', 'remote')
        self.codes[web], self.codes[web.host] = CRITICAL, DOWN
        web.launch_check(time.time())
        self.wait(1)
        self.assertEqual(('HARD', 'PENDING'), (web.state_type, web.host.state))
        self.wait(30)
        self.assertEqual(['remote DOWN'], self.messages())
        self.codes[web.host] = UP
        self.wait(12)
        self.assertCountEqual(['remote UP', 'web CRITICAL'], self.messages())


class TestChangedPeriod(NotificationTest):
    """The notifications that wait for the start of the period, when it is another one"""

    WEB = """
define service{
    use                     a-service
    host_name               srv
    service_description     web
    notification_period     day
    notification_interval   %d
    %s
}
"""

    def start_problem(self, interval=1440, line=''):
        """The service fails during the night"""
        self.start(self.WEB % (interval, line), '20:00')
        self.wait(6)
        self.codes[self.service('web')] = CRITICAL
        self.wait(30)
        self.assertEqual('HARD', self.service('web').state_type)
        self.assertEqual([], self.messages())

    def test_command(self):
        for interval in (0, 1440):
            self.start_problem(interval)
            self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;24x7')
            self.wait(1)
            self.assertEqual(['web CRITICAL'], self.messages())
            self.wait(60)
            self.assertEqual([], self.messages())

    def test_command_for_a_host(self):
        self.start("""
define host{
    use                     a-host
    host_name               web
    notification_period     day
    check_interval          5
}
""", '20:00')
        self.wait(6)
        self.codes[self.host('web')] = DOWN
        self.wait(30)
        self.assertEqual([], self.messages())
        self.command('CHANGE_HOST_NOTIFICATION_TIMEPERIOD;web;24x7')
        self.wait(1)
        self.assertEqual(['web DOWN'], self.messages())
        self.command('CHANGE_HOST_NOTIFICATION_TIMEPERIOD;web;nowhere')
        self.assertEqual('24x7', self.host('web').notification_period.get_name())

    def test_other_way(self):
        self.start_problem()
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;24x7')
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;day')
        self.wait(60)
        self.assertEqual([], self.messages())
        self.wait(12 * 60, step=5)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_back_to_the_configuration(self):
        self.start(self.WEB.replace(' day', ' 24x7') % (1440, ''), '20:00')
        self.wait(6)
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;day')
        self.codes[self.service('web')] = CRITICAL
        self.wait(60)
        self.assertEqual([], self.messages())
        self.command('CHANGE_SVC_MODATTR;srv;web;0')
        self.wait(1)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_configuration_changed(self):
        self.start_problem()
        self.restart()
        self.wait(10)
        self.assertEqual([], self.messages())
        self.restart('notification_period     day', 'notification_period     24x7')
        self.wait(1)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_first_notification_delay(self):
        """The delay is not shorter"""
        self.start_problem(line='first_notification_delay 60')
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;24x7')
        self.wait(30)
        self.assertEqual([], self.messages())
        self.wait(30)
        self.assertEqual(['web CRITICAL'], self.messages())

    def test_reminder(self):
        """It is not sent before its time"""
        self.start_problem(120)
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;24x7')
        self.wait(1)
        told = self.minutes()
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;day')
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;24x7')
        self.wait(130)
        self.assertEqual([told[0], told[0] + 120], self.minutes())

    def test_recovery(self):
        """It waits for the start of the period too"""
        self.start(self.WEB % (0, ''), '17:00')
        web = self.service('web')
        self.wait(6)
        self.codes[web] = CRITICAL
        self.wait(30)
        self.assertEqual(['web CRITICAL'], self.messages())
        self.wait(60)
        self.codes[web] = OK
        self.wait(10)
        self.assertEqual([], self.messages())
        self.command('CHANGE_SVC_NOTIFICATION_TIMEPERIOD;srv;web;24x7')
        self.wait(1)
        self.assertEqual(['web OK'], self.messages())


class TestReminders(NotificationTest):
    """notification_interval is counted from the message that the contacts got."""

    SERVICE = """
define service{
    use                     %s
    host_name               srv
    service_description     web
    notification_options    c,r
    notification_interval   60
    max_check_attempts      1
    %s
}
"""

    def test_first_message_after_another_state(self):
        """A WARNING that is not notified, 50 minutes before the CRITICAL"""
        self.start(self.SERVICE % ('passive-service', ''))
        web = self.service('web')
        self.passive(web, WARNING)
        self.wait(50)
        self.assertEqual([], self.messages())
        self.passive(web, CRITICAL)
        self.wait(3 * 60)
        self.assertEqual([51, 111, 171], self.minutes())

    def test_first_message_of_an_active_service(self):
        self.start(self.SERVICE % ('a-service', 'check_interval 40'))
        web = self.service('web')
        self.codes[web] = WARNING
        while web.state != 'WARNING':
            self.wait(1)
        self.codes[web] = CRITICAL
        self.wait(3 * 60)
        minutes = self.minutes()
        self.assertEqual([60, 60], [b - a for (a, b) in zip(minutes, minutes[1:])])

    def test_scheduler_stopped(self):
        """The reminder of this time leaves late, the next one counts from it"""
        self.start(self.SERVICE % ('passive-service', ''))
        self.wait(9)
        self.passive(self.service('web'), CRITICAL)
        self.wait(51)  # 10:00
        self.assertEqual([10], self.minutes())
        time.sleep(50 * 60)
        self.restart()
        self.wait(100)
        self.assertEqual([10, 61, 121], self.minutes())


class TestLostNotification(NotificationTest):
    """A HARD problem without notification in progress"""

    OBJECTS = """
define service{
    use                     a-service
    host_name               srv
    service_description     web
    notification_interval   %d
}
"""

    def start_problem(self, interval):
        self.start(self.OBJECTS % interval)
        self.wait(6)
        self.codes[self.service('web')] = CRITICAL

    def test_problem_that_an_older_version_did_not_notify(self):
        """It removed the notification that something blocked"""
        for interval in (0, 60):
            self.start_problem(interval)
            self.command('DISABLE_NOTIFICATIONS')
            self.wait(20)
            self.service('web').remove_in_progress_notifications()
            self.restart()
            self.command('ENABLE_NOTIFICATIONS')
            self.wait(10)
            self.assertEqual(['web CRITICAL'], self.messages())
            self.wait(45)
            self.assertEqual([], self.messages())

    def test_queue_too_long(self):
        """The reminders go on, at their pace"""
        for interval, reactionner_clock in ((0, 0), (60, 0), (60, 3600), (60, -3600)):
            with self.subTest(interval=interval, reactionner_clock=reactionner_clock):
                self.check_queue_too_long(interval, reactionner_clock)

    def check_queue_too_long(self, interval, reactionner_clock):
        self.start_problem(interval)
        self.reactionner_clock = reactionner_clock
        self.wait(20)
        minute = self.minutes()[0]
        web = self.service('web')
        for n in list(web.notifications_in_progress.values()):
            web.remove_in_progress_notification(n)
            del self.sched.actions[n.id]
        self.wait(60)
        minutes = self.minutes()
        if interval:
            self.assertEqual(2, len(minutes))
            self.assertIn(minutes[1] - minute, range(60, 67))
        else:
            self.assertEqual([minute], minutes)


class TestDependencies(NotificationTest):
    """A problem explained by another one is notified if it stays after it."""

    OBJECTS = """
define service{
    use                     a-service
    host_name               srv
    service_description     database
}
define service{
    use                     a-service
    host_name               srv
    service_description     application
    %s
}
"""
    DEPENDENCY = """
define servicedependency{
    host_name                       srv
    service_description             database
    dependent_service_description   application
    notification_failure_criteria   w,u,c
    dependency_period               day
}
"""

    def start_failure(self, line='service_dependencies srv,database', objects='', at='09:00'):
        """The database fails, then the application"""
        self.start(self.OBJECTS % line + objects, at)
        self.wait(6)
        database, application = self.service('database'), self.service('application')
        self.codes[database] = CRITICAL
        self.wait(10)
        self.assertEqual(['database CRITICAL'], self.messages())
        self.codes[application] = CRITICAL
        self.wait(30)
        self.assertEqual('HARD', application.state_type)
        return database, application

    def test_problem_that_stays_after_the_master(self):
        for interval in (0, 1440):
            database, application = self.start_failure(
                'service_dependencies srv,database\n notification_interval %d' % interval)
            self.assertEqual([], self.messages())
            self.codes[database] = OK
            self.wait(12)
            self.assertCountEqual(['database OK', 'application CRITICAL'], self.messages())
            self.wait(12 * 60)
            self.assertEqual([], self.messages())

    def test_problem_that_ends_with_the_master(self):
        database, application = self.start_failure()
        self.codes[database] = self.codes[application] = OK
        self.wait(60)
        self.assertEqual(['database OK'], self.messages())

    def test_reminders(self):
        """They stop when the master fails too"""
        self.start(self.OBJECTS % 'service_dependencies srv,database\n notification_interval 30')
        self.wait(6)
        database, application = self.service('database'), self.service('application')
        self.codes[application] = CRITICAL
        self.wait(50)
        self.assertEqual(['application CRITICAL'] * 2, self.messages())
        self.codes[database] = CRITICAL
        self.wait(120)
        self.assertEqual(['database CRITICAL'], self.messages())
        self.codes[database] = OK
        self.wait(20)
        self.assertCountEqual(['database OK', 'application CRITICAL'], self.messages())
        # The contacts were told
        self.codes[database] = CRITICAL
        self.wait(12)
        self.codes[application] = OK
        self.wait(12)
        self.assertEqual(['database CRITICAL', 'application OK'], self.messages())

    def test_period_of_the_dependency(self):
        self.start_failure('', self.DEPENDENCY)
        self.assertEqual([], self.messages())
        self.start_failure('', self.DEPENDENCY, at='19:00')
        self.assertEqual(['application CRITICAL'], self.messages())

    def test_end_of_the_period_of_the_dependency(self):
        self.start_failure('', self.DEPENDENCY, at='17:00')
        self.assertEqual([], self.messages())
        self.wait(30)
        self.assertEqual(['application CRITICAL'], self.messages())

    def test_host_down_without_the_unknown_option(self):
        self.start(self.OBJECTS % 'notification_options w,c,r')
        self.wait(6)
        srv, application = self.host(), self.service('application')
        self.codes[srv] = DOWN
        self.codes[application] = CRITICAL
        self.wait(30)
        self.assertEqual(['srv DOWN'], self.messages())
        self.codes[srv] = UP
        self.wait(12)
        self.assertEqual(['srv UP', 'application CRITICAL'], self.messages())

    def test_unreachable_host(self):
        """Without the option u, it is notified when a parent is back"""
        self.start("""
define host{
    use                     a-host
    host_name               web
    parents                 srv
    notification_options    d,r
}
""")
        self.wait(6)
        srv, web = self.host(), self.host('web')
        self.codes[srv] = self.codes[web] = DOWN
        self.wait(30)
        self.assertEqual(['srv DOWN'], self.messages())
        self.assertEqual(('UNREACHABLE', 'HARD'), (web.state, web.state_type))
        self.codes[srv] = UP
        self.wait(12)
        self.assertEqual(['srv UP', 'web DOWN'], self.messages())


class TestFlapping(NotificationTest):

    LINK = """
define service{
    use                     passive-service
    host_name               srv
    service_description     link
    flap_detection_enabled  1
    low_flap_threshold      20
    high_flap_threshold     30
    %s
}
"""

    def start_flapping(self, line='max_check_attempts 1', objects=''):
        self.start(self.LINK % line + objects)
        link = self.service('link')
        for _ in range(20):
            self.result(link, OK)
        self.assertEqual([], self.messages())
        while not link.is_flapping:
            for code in (CRITICAL, CRITICAL, OK, OK):
                self.result(link, code)
        return link

    def result(self, item, code):
        self.passive(item, code)
        self.wait(5)

    def test_problem_that_stays_after_the_flapping(self):
        for interval in (0, 60):
            for attempts in (1, 2):
                link = self.start_flapping('max_check_attempts %d\n notification_interval %d'
                                           % (attempts, interval))
                messages = self.messages()
                self.assertEqual(1, messages.count('link FLAPPINGSTART'))
                while link.is_flapping:
                    self.assertEqual([], self.messages())
                    self.result(link, CRITICAL)
                self.wait(5)
                self.assertCountEqual(['link FLAPPINGSTOP', 'link CRITICAL'], self.messages())
                self.wait(8 * 60)
                self.assertEqual(['link CRITICAL'] * (8 if interval else 0), self.messages())

    def test_problem_known_before_the_flapping(self):
        """Flapping between WARNING and CRITICAL: the reminders go on after it"""
        self.start(self.LINK % 'notification_interval 60')
        link = self.service('link')
        for code in [OK] * 20 + [CRITICAL] * 2:
            self.result(link, code)
        self.assertEqual(['link CRITICAL'], self.messages())
        while not link.is_flapping:
            for code in (WARNING, CRITICAL):
                self.result(link, code)
        self.messages()
        while link.is_flapping:
            self.result(link, CRITICAL)
        self.wait(5)
        self.assertCountEqual(['link FLAPPINGSTOP', 'link CRITICAL'], self.messages())
        self.result(link, OK)
        self.assertEqual(['link OK'], self.messages())

    def test_contact_without_the_option(self):
        link = self.start_flapping('contacts day-worker')
        self.assertNotIn('link FLAPPINGSTART', self.messages('day-worker'))
        while link.is_flapping:
            self.result(link, CRITICAL)
        self.wait(5)
        self.assertEqual(['link CRITICAL'], self.messages('day-worker'))

    def test_recovery_during_the_flapping(self):
        link = self.start_flapping()
        self.messages()
        while link.is_flapping:
            self.result(link, OK)
        self.wait(60)
        self.assertEqual(['link FLAPPINGSTOP'], self.messages())

    def test_flapping_that_starts_with_a_change_of_state(self):
        """With max_check_attempts 1 it always does"""
        self.start_flapping()
        self.assertIn('link FLAPPINGSTART', self.messages())

    def test_event_of_the_same_moment(self):
        """A recovery does not remove the notification of a downtime that starts"""
        link = self.start_flapping()
        link.is_flapping = False
        link.flapping_changes = []
        self.result(link, CRITICAL)
        self.messages()
        self.command('SCHEDULE_SVC_DOWNTIME;srv;link;%d;%d;1;0;0;admin;work'
                     % (time.time(), time.time() + 3600))
        self.sched.update_downtimes_and_comments()
        self.passive(link, OK)
        self.wait(5)
        self.assertEqual(['link DOWNTIMESTART'], self.messages())


if __name__ == '__main__':
    unittest.main()
