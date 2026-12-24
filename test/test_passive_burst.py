#!/usr/bin/env python

# Several passive results of the same object can come before the scheduler reads the first one.

import pickle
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
    contacts                oncall
}
define contact{
    contact_name            oncall
    notificationways        nw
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

    def command(self, text):
        self.sched.run_external_command('[%d] %s' % (time.time(), text))

    def results(self, command, *results):
        for (status, output) in results:
            self.command('%s;%d;%s' % (command, status, output))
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

    def test_one_host_check(self):
        """Each event checked the host again: with a host that is down, each check gave an alert
        of the host and launched its event handler."""
        self.host.active_checks_enabled = True
        for in_checking in (True, False):
            with self.subTest(in_checking=in_checking):
                self.host.checks_in_progress = []
                self.host.state = 'UP'
                self.clear_logs()
                if in_checking:
                    self.host.launch_check(time.time() + 300)
                    self.sched.get_new_actions()
                for i in range(21):
                    self.command('PROCESS_SERVICE_CHECK_RESULT;h;trap;2;trap %d' % i)
                # The last one waits for the next turn
                for (turn, waiting) in ((1, 20), (2, 1)):
                    self.sched.consume_results()
                    self.sched.get_new_actions()
                    asked, = [self.sched.checks[c.id]
                              for c in self.sched.get_to_run_checks(True, False)]
                    self.assertIs(self.host, asked.ref)
                    self.assertEqual(waiting, len(asked.depend_on_me))
                    events = list(asked.depend_on_me)
                    asked.exit_status, asked.check_time = 2, time.time()
                    asked.status = 'waitconsume'
                    self.sched.consume_results()
                    self.assertEqual([[]] * waiting, [event.depend_on for event in events])
                    self.assertEqual(turn, self.logs().count('HOST ALERT: h;DOWN'))

    def turn(self, status):
        """A result of the volatile service, until its message is ready for the reactionner."""
        self.command('PROCESS_SERVICE_CHECK_RESULT;h;trap;%d;x' % status)
        self.sched.get_new_actions()
        self.sched.consume_results()
        self.sched.get_new_actions()
        self.sched.scatter_master_notifications()

    def taken(self):
        """The messages that the reactionner takes now."""
        return [self.sched.actions[a.id].type for a in self.sched.get_to_run_checks(False, True)]

    def test_message_of_a_problem_that_is_over(self):
        """The recovery came before the reactionner took the message: it was sent alone."""
        for problem in ([], ['PROBLEM']):
            self.turn(2)
            if problem:
                self.assertEqual(problem, self.taken())
            self.turn(0)
            self.assertEqual(['RECOVERY'] if problem else [], self.taken())

    def test_message_after_a_restart(self):
        """The reactionner takes it from the next scheduler, that read it in the retention."""
        self.turn(2)
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data()))
        self.setUp()
        self.sched.restore_retention_data(data)
        self.assertEqual(['PROBLEM'], self.taken())
        self.turn(0)
        self.assertEqual(['RECOVERY'], self.taken())

    def test_active_result_of_the_same_turn(self):
        """The answer of the poller replaced the event, that was lost."""
        service = self.sched.services.find_srv_by_name_and_hostname('h', 'trap')
        for traps in (1, 2):
            service.launch_check(time.time(), force=True)
            self.sched.get_new_actions()
            running, = [c for c in self.sched.get_to_run_checks(True, False)
                        if self.sched.checks[c.id].ref is service]
            running.exit_status, running.check_time, running.status = 0, time.time(), 'done'
            running.get_outputs('active', 1000)
            self.sched.waiting_results.append(running)
            self.assertEqual(
                ['h;trap;CRITICAL;HARD;1;door'] * traps,
                self.results('PROCESS_SERVICE_CHECK_RESULT;h;trap', *[(2, 'door')] * traps))
            self.assertEqual('CRITICAL', service.state)
            self.clear_logs()

    def test_forced_check(self):
        """It did nothing: the check in progress was the one that held the passive result."""
        for (name, forced) in (('trap', 'SCHEDULE_FORCED_SVC_CHECK;h;trap;%d'),
                               (None, 'SCHEDULE_FORCED_HOST_CHECK;h;%d')):
            item = self.host
            if name:
                item = self.sched.services.find_srv_by_name_and_hostname('h', name)
                self.command('PROCESS_SERVICE_CHECK_RESULT;h;trap;1;passive')
            else:
                self.command('PROCESS_HOST_CHECK_RESULT;h;2;passive')
            self.command(forced % time.time())
            self.sched.get_new_actions()
            self.assertIn(item, [self.sched.checks[c.id].ref
                                 for c in self.sched.get_to_run_checks(True, False)])
            self.assertEqual('passive', item.output)

    def test_output_after_a_result(self):
        """It gave the state from before the result: the problem was over at once."""
        self.command('PROCESS_SERVICE_CHECK_RESULT;h;s;2;bad')
        self.command('PROCESS_SERVICE_OUTPUT;h;s;disk 3 is dead')
        self.command('PROCESS_HOST_CHECK_RESULT;h;2;bad')
        self.command('PROCESS_HOST_OUTPUT;h;no power')
        self.scheduler_loop(2, [])
        service = self.sched.services.find_srv_by_name_and_hostname('h', 's')
        self.assertEqual(('CRITICAL', 'disk 3 is dead'), (service.state, service.output))
        self.assertEqual(('DOWN', 'no power'), (self.host.state, self.host.output))


if __name__ == '__main__':
    unittest.main()
