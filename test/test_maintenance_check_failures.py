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


if __name__ == '__main__':
    unittest.main()
