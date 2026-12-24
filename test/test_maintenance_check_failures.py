#!/usr/bin/env python

# Without a clear answer of the maintenance check, the object is in production:
# in maintenance, nobody would be notified.

import os
import pickle
import time

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = contacts('ann') + """
define command{
    command_name    maintenance
    command_line    /bin/true $HOSTNAME$
}
define command{
    command_name    missing
    command_line    /nonexistent/program --password secret
}
define command{
    command_name    not_executable
    command_line    $TEST_FILE$
}
define timeperiod{
    timeperiod_name     night
    alias               night
    %(days)s
}
define host{
    use                         gen-host
    host_name                   h
    contacts                    ann
    notification_options        d,u,r
    %(host)s
}
define service{
    use                         gen-service
    host_name                   h
    service_description         s
    contacts                    ann
    notification_options        w,u,c,r
    %(service)s
}
"""

DAYS = '\n    '.join(
    '%s    00:00-06:00,22:00-24:00' % day for day in (
        'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'))

ENABLED = """
    maintenance_checks_enabled  1
    maintenance_check_command   maintenance
    maintenance_check_period    24x7
    maintenance_check_interval  5
"""


class MaintenanceTest(ConfFromText):

    def load_with(self, host=ENABLED, service=ENABLED):
        self.load(OBJECTS % {'days': DAYS, 'host': host, 'service': service})
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h')
        self.service = self.sched.services.find_srv_by_name_and_hostname('h', 's')
        self.items = (self.host, self.service)

    def answer(self, status, items=None, timeout=False):
        self.scheduler_loop(1, [
            {'item': item, 'exit_status': status, 'output': 'answer %d' % status,
             'check_variant': 'maintenance', 'timeout': timeout}
            for item in items or self.items], do_sleep=False)
        self.sched.checks.clear()

    def wait(self, minutes):
        for _ in range(minutes):
            time.sleep(60)
            self.sched.update_downtimes_and_comments()

    def assert_maintenance(self, wanted, items=None):
        for item in items or self.items:
            self.assertEqual(
                (wanted, wanted, 'MAINTENANCE' if wanted else 'PRODUCTION'),
                (item.in_scheduled_downtime, item.in_maintenance is not None,
                 item.maintenance_state), item.get_full_name())


class TestMaintenanceProgram(MaintenanceTest):

    def launch(self, item, variant):
        """Launch the check like a poller, and give back its result."""
        item.checks_in_progress = []  # not the one planned at the start
        item.launch_check(time.time(), force=True, check_variant=variant)
        self.sched.get_new_actions()
        check = item.get_checks_in_progress(variant)[0]
        self.sched.checks = {check.id: check}
        shell = pickle.loads(pickle.dumps(check.copy_shell()))
        shell.execute()
        while shell.status == 'launched':
            time.sleep(0.1)
            shell.check_finished(8192)
        self.sched.put_results(shell)
        self.sched.consume_results()
        self.sched.update_downtimes_and_comments()
        return shell

    def test_program_that_can_not_be_launched(self):
        script = os.path.join(os.getcwd(), 'not_executable.sh')
        with open(script, 'w') as f:
            f.write('#!/bin/sh\nexit 0\n')
        self.addCleanup(os.remove, script)
        for command in ('missing', 'not_executable'):
            with self.subTest(command=command):
                directives = ENABLED.replace('   maintenance\n', '   %s\n' % command)
                self.load(OBJECTS.replace('$TEST_FILE$', script) % {
                    'days': DAYS, 'host': directives, 'service': directives})
                self.assert_correct()
                for item in (self.sched.hosts.find_by_name('h'),
                             self.sched.services.find_srv_by_name_and_hostname('h', 's')):
                    self.launch(item, 'maintenance')
                    self.assertEqual(('PRODUCTION', []), (
                        item.maintenance_state, item.downtimes))
                    self.assertIn('invalid return code (3)', self.logs())
                    # The reason, not only the code
                    self.assertRegex(self.logs(), 'Its output: .*(No such file|Permission)')

    def test_state_check_that_can_not_be_launched(self):
        """It is still a problem of the object, like before."""
        self.load_with()
        self.host.check_command = self.host.maintenance_check_command
        self.host.check_command.command.command_line = '/nonexistent/program'
        self.assertEqual(2, self.launch(self.host, 'state').exit_status)
        self.assertEqual('DOWN', self.host.state)


class TestMaintenanceDeadline(MaintenanceTest):

    def test_confirmed(self):
        self.load_with()
        for _ in range(10):
            self.answer(2)
            self.wait(14)
            self.assert_maintenance(True)
        self.answer(0)
        self.assert_maintenance(False)

    def test_other_codes(self):
        self.load_with()
        for status in (1, 3, 127):
            self.answer(2)
            self.assert_maintenance(True)
            self.answer(status)
            self.assert_maintenance(False)

    def test_the_checks_stop(self):
        """Three intervals after the last answer, the maintenance ends."""
        self.load_with()
        self.answer(2)
        self.clear_logs()
        self.wait(14)
        self.assert_maintenance(True)
        self.wait(3)
        self.assert_maintenance(False)
        self.assertIn('[h/s] back to production: no maintenance check confirmed', self.logs())
        self.assertIn('HOST MAINTENANCE ALERT: h;PRODUCTION', self.logs())
        self.assertIn('SERVICE MAINTENANCE ALERT: h;s;PRODUCTION', self.logs())
        self.assertIn('HOST DOWNTIME ALERT: h;STOPPED', self.logs())

    def test_only_timeouts(self):
        """A timeout does not end the maintenance, and does not make it longer."""
        self.load_with()
        self.answer(2)
        for _ in range(2):
            self.wait(5)
            self.answer(2, timeout=True)
            self.assert_maintenance(True)
        self.wait(7)
        self.assert_maintenance(False)
        self.answer(2, timeout=True)
        self.assert_maintenance(False)

    def test_disabled_during_the_maintenance(self):
        """The command is not launched any more after a change of the configuration."""
        self.load_with()
        self.answer(2)
        data = self.sched.get_retention_data()
        disabled = ENABLED.replace('enabled  1', 'enabled  0')
        self.load_with(disabled, disabled)
        self.sched.restore_retention_data(data)
        self.assertEqual(1, self.host.maintenance_state_id)
        self.wait(1)
        self.assert_maintenance(False)

    def test_restart(self):
        """The first check after a long stop has the time to give its answer."""
        self.load_with()
        self.answer(2)
        data = self.sched.get_retention_data()
        time.sleep(24 * 3600)
        # A file of an older version has no date
        for item in (data['hosts']['h'], data['services']['h', 's']):
            self.assertIn('maintenance_confirmed_at', item)
        del data['hosts']['h']['maintenance_confirmed_at']
        self.load_with()
        self.sched.restore_retention_data(data)
        self.wait(14)
        self.assert_maintenance(True)
        self.answer(2)
        self.wait(14)
        self.assert_maintenance(True)
        self.wait(3)
        self.assert_maintenance(False)

    def test_checks_only_the_night(self):
        """The last answer of the night is good until the next night."""
        directives = ENABLED.replace('24x7', 'night')
        self.load_with(directives, directives)
        now = time.localtime()
        six = time.mktime((now[0], now[1], now[2] + 1, 5, 58, 0, 0, 0, -1))
        time.sleep(six - time.time())
        self.answer(2)
        self.wait(15 * 60)
        self.assert_maintenance(True)
        self.wait(100)
        self.assert_maintenance(False)

    def test_longer_retry(self):
        directives = ENABLED + 'maintenance_retry_interval  20\n'
        self.load_with(directives, directives)
        self.answer(2)
        self.wait(59)
        self.assert_maintenance(True)
        self.wait(3)
        self.assert_maintenance(False)

    def test_change_of_the_system_time(self):
        self.load_with()
        self.answer(2)
        for item in self.items:
            date = item.maintenance_confirmed_at
            item.compensate_system_time_change(3600)
            self.assertEqual(date + 3600, item.maintenance_confirmed_at)


class TestMaintenanceConfiguration(MaintenanceTest):

    def dates(self, item, count, state=0):
        """The dates of the next maintenance checks."""
        dates = []
        for _ in range(count):
            item.schedule()
            self.assertEqual(1, len(item.get_checks_in_progress('maintenance')))
            dates.append(item.next_maintenance_chk)
            time.sleep(max(0, item.next_maintenance_chk - time.time()))
            self.answer(state, [item])
        return dates

    def test_without_interval(self):
        directives = ENABLED.replace('maintenance_check_interval  5', '')
        self.load_with(directives, directives)
        for name in ('host::h', 'service::h/s'):
            self.assertRegex(self.logs(), r'WARNING.*\[%s\] maintenance_check_interval is not '
                                          r'set' % name)
        for item in self.items:
            for state in (0, 2):
                dates = self.dates(item, 4, state)
                self.assertEqual([300, 300], [b - a for a, b in zip(dates[1:], dates[2:])])
            self.wait(14)
            self.assert_maintenance(True, [item])
            self.wait(3)
            self.assert_maintenance(False, [item])

    def test_without_interval_and_disabled(self):
        self.load_with('maintenance_check_command  maintenance', '')
        self.assertNotIn('[host::h] maintenance', self.logs())

    def test_with_intervals(self):
        self.load_with(ENABLED + 'maintenance_retry_interval  2\n')
        self.assertNotRegex(self.logs(), 'WARNING.*maintenance')
        for state, interval in ((0, 300), (2, 120), (0, 300)):
            # The first one was planned before the answer
            self.dates(self.host, 1, state)
            dates = self.dates(self.host, 3, state)
            self.assertEqual([interval, interval],
                             [b - a for a, b in zip(dates, dates[1:])])

    def test_without_period(self):
        """Like without a check_period: always."""
        directives = ENABLED.replace('maintenance_check_period    24x7', '')
        self.load_with(directives, directives)
        self.assertIsNone(self.host.maintenance_check_period or None)
        self.answer(2)
        self.assert_maintenance(True)
        self.answer(0)
        self.assert_maintenance(False)

    def test_without_command(self):
        for command in ('', 'maintenance_check_command  unknown'):
            with self.subTest(command=command):
                directives = 'maintenance_checks_enabled  1\n' + command
                self.load_with(directives, directives)
                for name in ('host::h', 'service::h/s'):
                    self.assertRegex(self.logs(), r'WARNING.*\[%s\] maintenance_checks_enabled '
                                                  r'is ignored without' % name)
                self.sched.schedule()
                for item in self.items:
                    self.assertTrue(item.is_in_checking())
                    self.assertFalse(item.is_in_checking('maintenance'))


if __name__ == '__main__':
    unittest.main()
