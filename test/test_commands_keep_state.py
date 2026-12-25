#!/usr/bin/env python

# Some commands do not give a new result: they must not change the state.

import time

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = contacts('ann') + """
define command{
    command_name    maintenance
    command_line    /bin/true
}
define host{
    use                         gen-host
    host_name                   h
    contacts                    ann
    notification_options        d,u,r
    max_check_attempts          3
    hostgroups                  hg
    maintenance_checks_enabled  1
    maintenance_check_command   maintenance
    maintenance_check_period    24x7
    maintenance_check_interval  5
}
define hostgroup{
    hostgroup_name  hg
}
define servicegroup{
    servicegroup_name  sg
}
define service{
    use                         gen-service
    host_name                   h
    service_description         s
    contacts                    ann
    notification_options        w,u,c,r
    max_check_attempts          3
    servicegroups               sg
    maintenance_checks_enabled  1
    maintenance_check_command   maintenance
    maintenance_check_period    24x7
    maintenance_check_interval  5
}
"""


class TestCommandsKeepState(ConfFromText):

    def setUp(self):
        self.load(OBJECTS)
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h')
        self.service = self.sched.services.find_srv_by_name_and_hostname('h', 's')

    def command(self, line):
        self.sched.run_external_command('[%d] %s' % (time.time(), line))

    def state(self, item):
        return item.state, item.state_type, item.attempt, item.output

    def results(self, item, count, status):
        self.scheduler_loop(count, [[item, status, 'result %d' % status]], do_sleep=False)
        # scheduler_loop() forgets the checks of the item, not the ones of the scheduler
        self.sched.checks.clear()

    def assert_quiet_after(self, item, line):
        """The command changes nothing in the state, now and later, and nobody is notified."""
        item.schedule()
        self.assertTrue(item.is_in_checking())
        self.scheduler_loop(1, [], do_sleep=False)
        before = self.state(item)
        self.clear_logs()
        self.command(line)
        self.assertFalse(item.active_checks_enabled)
        self.assertEqual([], item.checks_in_progress)
        self.scheduler_loop(3, [], do_sleep=False)
        self.assertEqual(before, self.state(item))
        self.assertFalse(item.is_in_checking())
        self.assertEqual({}, {i: c for i, c in self.sched.checks.items() if c.ref is item})
        self.assertNotRegex(self.logs(), 'ALERT|NOTIFICATION|EVENT HANDLER')

    def test_disable_the_checks_of_a_host(self):
        for line in ('DISABLE_HOST_CHECK;h', 'DISABLE_HOSTGROUP_HOST_CHECKS;hg',
                     'DISABLE_SERVICEGROUP_HOST_CHECKS;sg'):
            for status, count in ((2, 3), (2, 2), (0, 1)):
                with self.subTest(line=line, status=status, count=count):
                    self.results(self.host, 1, 0)
                    self.results(self.host, count, status)
                    self.assertEqual('DOWN' if status else 'UP', self.host.state)
                    self.assert_quiet_after(self.host, line)
                    self.command('ENABLE_HOST_CHECK;h')

    def test_disable_the_checks_of_a_service(self):
        self.results(self.host, 1, 0)
        for line in ('DISABLE_SVC_CHECK;h;s', 'DISABLE_HOST_SVC_CHECKS;h',
                     'DISABLE_HOSTGROUP_SVC_CHECKS;hg', 'DISABLE_SERVICEGROUP_SVC_CHECKS;sg'):
            for status, count in ((2, 3), (1, 2), (3, 3), (0, 1)):
                with self.subTest(line=line, status=status, count=count):
                    self.results(self.service, 1, 0)
                    self.results(self.service, count, status)
                    self.assert_quiet_after(self.service, line)
                    self.command('ENABLE_SVC_CHECK;h;s')

    def test_disable_before_the_first_check(self):
        """No result came: it is not UP nor OK."""
        for item, line in ((self.host, 'DISABLE_HOST_CHECK;h'),
                           (self.service, 'DISABLE_SVC_CHECK;h;s')):
            self.assertEqual('PENDING', item.state)
            self.assert_quiet_after(item, line)
            self.assertEqual(0, item.has_been_checked)

    def test_maintenance_check_in_progress(self):
        """The state 2 of the service is not a maintenance."""
        self.results(self.host, 1, 0)
        self.results(self.service, 3, 2)
        self.assertEqual('CRITICAL', self.service.state)
        self.service.schedule()
        self.assertTrue(self.service.is_in_checking('maintenance'))
        self.command('DISABLE_SVC_CHECK;h;s')
        self.scheduler_loop(2, [], do_sleep=False)
        self.assertEqual((0, []),
                         (self.service.maintenance_state_id, self.service.downtimes))

    def test_a_result_already_there_is_kept(self):
        self.results(self.host, 1, 0)
        self.command('PROCESS_HOST_CHECK_RESULT;h;2;lost')
        self.command('DISABLE_HOST_CHECK;h')
        self.scheduler_loop(2, [], do_sleep=False)
        self.assertEqual(('DOWN', 'SOFT', 1, 'lost'), self.state(self.host))

    def test_check_asked_by_a_service(self):
        """The check of the host that a broken service asked is forgotten too."""
        self.results(self.host, 1, 0)
        self.results(self.service, 1, 0)
        time.sleep(3600)
        self.command('PROCESS_SERVICE_CHECK_RESULT;h;s;2;broken')
        self.sched.get_new_actions()
        self.sched.consume_results()
        self.sched.get_new_actions()
        check = self.host.checks_in_progress[0]
        self.assertEqual([self.service], [c.ref for c in check.depend_on_me])
        self.command('DISABLE_HOST_CHECK;h')
        self.scheduler_loop(2, [], do_sleep=False)
        self.assertNotIn(check.id, self.sched.checks)
        self.assertEqual([[]], [c.depend_on for c in check.depend_on_me])
        self.assertEqual(('CRITICAL', 'SOFT', 1, 'broken'), self.state(self.service))
        self.assertEqual('UP', self.host.state)

    def test_enable_again(self):
        self.results(self.service, 1, 0)
        self.service.schedule()
        self.command('DISABLE_SVC_CHECK;h;s')
        self.scheduler_loop(1, [], do_sleep=False)
        self.command('ENABLE_SVC_CHECK;h;s')
        self.sched.schedule()
        self.assertTrue(self.service.is_in_checking())

    def test_new_output(self):
        """PROCESS_*_OUTPUT gives the text, not a state."""
        self.results(self.host, 1, 0)
        self.results(self.service, 1, 0)
        for status, state in ((2, 'DOWN'), (0, 'UP')):
            self.results(self.host, 3, status)
            self.clear_logs()
            self.command('PROCESS_HOST_OUTPUT;h;new text|a=1')
            self.scheduler_loop(2, [], do_sleep=False)
            self.assertEqual((state, 'HARD', 'new text', 'a=1'), (
                self.host.state, self.host.state_type, self.host.output, self.host.perf_data))
            self.assertNotRegex(self.logs(), 'HOST ALERT|NOTIFICATION')
        for status, state in ((1, 'WARNING'), (2, 'CRITICAL'), (3, 'UNKNOWN'), (0, 'OK')):
            self.results(self.service, 3, status)
            self.clear_logs()
            self.command('PROCESS_SERVICE_OUTPUT;h;s;new text')
            self.scheduler_loop(2, [], do_sleep=False)
            self.assertEqual((state, 'HARD', 'new text'), (
                self.service.state, self.service.state_type, self.service.output))
            self.assertNotRegex(self.logs(), 'SERVICE ALERT|NOTIFICATION')

    def test_new_output_of_an_unreachable_host(self):
        self.results(self.host, 3, 2)
        self.host.set_unreachable()
        self.command('PROCESS_HOST_OUTPUT;h;new text')
        self.scheduler_loop(2, [], do_sleep=False)
        self.assertEqual('new text', self.host.output)
        self.assertNotEqual('UP', self.host.state)

    def test_trigger_that_changes_the_output_only(self):
        from shinken.trigger_functions import set_value
        self.results(self.host, 3, 2)
        set_value(self.host, 'new text')
        self.scheduler_loop(2, [], do_sleep=False)
        self.assertEqual(('DOWN', 'HARD', 'new text'), (
            self.host.state, self.host.state_type, self.host.output))


if __name__ == '__main__':
    unittest.main()
