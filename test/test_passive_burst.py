#!/usr/bin/env python

# Several passive results of the same object can come before the scheduler reads the first one.

import time

from conf_from_text import ConfFromText, unittest

OBJECTS = """
define host{
    use                     gen-host
    host_name               h
    active_checks_enabled   0
    max_check_attempts      3
}
define service{
    use                     gen-service
    host_name               h
    service_description     trap
    active_checks_enabled   0
    is_volatile             1
}
define service{
    use                     gen-service
    host_name               h
    service_description     s
    active_checks_enabled   0
    max_check_attempts      3
}
"""


class TestPassiveBurst(ConfFromText):

    def setUp(self):
        self.load(OBJECTS)
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h')
        self.scheduler_loop(1, [[self.host, 0, 'UP']])
        self.clear_logs()

    def results(self, command, *results):
        for (status, output) in results:
            self.sched.run_external_command(
                '[%d] %s;%d;%s' % (time.time(), command, status, output))
        self.scheduler_loop(2, [])
        return [line.split('ALERT: ')[1] for line in self.logs().splitlines() if 'ALERT: ' in line]

    def test_volatile_service(self):
        """Each one is an event."""
        self.assertEqual(
            ['h;trap;CRITICAL;HARD;1;door 1', 'h;trap;CRITICAL;HARD;1;door 2',
             'h;trap;WARNING;HARD;1;door 3'],
            self.results('PROCESS_SERVICE_CHECK_RESULT;h;trap',
                         (2, 'door 1'), (2, 'door 2'), (1, 'door 3')))

    def test_problem_and_recovery(self):
        for (name, command, problem, ok) in (
                ('h', 'PROCESS_HOST_CHECK_RESULT;h', 'DOWN', 'UP'),
                ('h;s', 'PROCESS_SERVICE_CHECK_RESULT;h;s', 'CRITICAL', 'OK')):
            self.clear_logs()
            self.assertEqual(
                ['%s;%s;SOFT;1;bad' % (name, problem), '%s;%s;SOFT;2;bad' % (name, problem),
                 '%s;%s;SOFT;3;good' % (name, ok)],
                self.results(command, (2, 'bad'), (2, 'bad'), (0, 'good')))
        # Nothing stays: the next results are read as usual
        for item in self.sched.iter_hosts_and_services():
            self.assertEqual([], item.checks_in_progress)
        self.assertEqual({}, self.sched.checks)


if __name__ == '__main__':
    unittest.main()
