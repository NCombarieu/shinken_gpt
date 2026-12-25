#!/usr/bin/env python

# Several passive results of the same object can come before the scheduler reads the first one.

import pickle
import time
from types import SimpleNamespace
from unittest import mock

from conf_from_text import ConfFromText, unittest
from shinken.action import Action
from shinken.http_client import HTTPException, HTTPNotReady
from shinken.objects.trigger import Trigger

OBJECTS = """
define host{
    use                     gen-host
    host_name               h
    active_checks_enabled   0
    max_check_attempts      3
    contacts                oncall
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
SMS = """
define command{
    command_name                    send-sms
    command_line                    /bin/true
    reactionner_tag                 sms
}
define notificationway{
    notificationway_name            sms
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_options       d,u,r
    service_notification_options    w,u,c,r
    host_notification_commands      send-sms
    service_notification_commands   send-sms
}
"""


class TestPassiveBurst(ConfFromText):

    objects = OBJECTS

    def setUp(self):
        self.load(self.objects)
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

    def main_loop(self):
        """One turn, in the order of the daemon, that the loop of the tests does not have."""
        for (name, function, _) in self.sched.recurrent_works.values():
            function()
            if name == 'delete_zombie_actions':
                return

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
                self.main_loop()
                # The main loop plans its normal check too
                asked, = [self.sched.checks[c.id]
                          for c in self.sched.get_to_run_checks(True, False)
                          if self.sched.checks[c.id].depend_on_me]
                self.assertIs(self.host, asked.ref)
                self.assertEqual(21, len(asked.depend_on_me))
                events = list(asked.depend_on_me)
                asked.exit_status, asked.check_time = 2, time.time()
                asked.status = 'waitconsume'
                self.main_loop()
                self.assertEqual([[]] * 21, [event.depend_on for event in events])
                self.assertEqual(1, self.logs().count('HOST ALERT: h;DOWN'))

    def turn(self, status):
        """A result of the volatile service, until its message is ready for the reactionner."""
        self.command('PROCESS_SERVICE_CHECK_RESULT;h;trap;%d;x' % status)
        self.main_loop()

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

    def test_reactionner_away_after_the_message(self):
        """The next problem cancelled the recovery, and nobody was told of the second one."""
        self.turn(2)
        self.assertEqual(['PROBLEM'], self.taken())
        for status in (0, 2, 0):
            self.turn(status)
        self.assertEqual(['RECOVERY'], self.taken())
        # He knows that it is over
        self.turn(2)
        self.turn(0)
        self.assertEqual([], self.taken())

    def test_one_reactionner_of_two_is_away(self):
        """The contact has a mail and an SMS. The mail was sent, and the SMS was forgotten: his
        last one said CRITICAL for ever."""
        def sent(tag):
            return [self.sched.actions[a.id].type
                    for a in self.sched.get_to_run_checks(False, True, reactionner_tags=[tag])]
        self.objects = OBJECTS.replace(' nw\n', ' nw,sms\n') + SMS
        self.setUp()
        for restart in (False, True):
            self.turn(2)
            self.assertEqual((['PROBLEM'], ['PROBLEM']), (sent('None'), sent('sms')))
            self.turn(0)
            self.assertEqual(['RECOVERY'], sent('None'))
            # As before for an older version, that does not tell him of a problem if he is there
            self.assertEqual(set(), self.service('trap').notified_contacts)
            if restart:
                self.restart()
            self.turn(2)
            self.turn(0)
            self.assertEqual(['RECOVERY'], sent('sms'))
            sent('None')

    def test_hook_of_the_modules(self):
        """It sees all the actions, once."""
        self.host.active_checks_enabled = True
        seen = []

        def hook(sched):
            seen.extend(a.id for item in sched.iter_hosts_and_services() for a in item.actions)
        self.sched.sched_daemon.modules_manager = mock.Mock(
            instances=[SimpleNamespace(get_name=str, hook_get_new_actions=hook)])
        self.turn(2)
        self.assertEqual(sorted(set(seen)), sorted(seen))
        self.assertLessEqual({c.id for c in self.host.checks_in_progress}, set(seen))
        self.assertTrue(self.host.checks_in_progress)

    def restart(self):
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data()))
        self.setUp()
        self.sched.restore_retention_data(data)

    def test_message_after_a_restart(self):
        """The reactionner takes it from the next scheduler, that read it in the retention."""
        self.turn(2)
        self.restart()
        self.assertEqual(['PROBLEM'], self.taken())
        self.turn(0)
        self.assertEqual(['RECOVERY'], self.taken())

    def test_contact_removed_before_a_restart(self):
        self.turn(2)
        self.taken()
        self.turn(0)
        self.objects = OBJECTS.replace('oncall', 'other')
        self.restart()
        self.assertEqual([], self.taken())
        self.turn(2)
        self.turn(0)
        self.turn(2)
        self.assertEqual(['PROBLEM'], self.taken())
        self.turn(0)
        self.assertEqual(['RECOVERY'], self.taken())

    def test_contact_replaced_before_he_was_told(self):
        """With notification_interval 0 the message went away with him: nobody was ever told."""
        def restart(name):
            self.objects = objects.replace('oncall', name)
            self.restart()
            self.main_loop()
            return self.taken()
        objects = OBJECTS.replace('is_volatile             1',
                                  'max_check_attempts      1\n    notification_interval   0')
        self.objects = objects
        self.setUp()
        self.turn(2)
        self.assertEqual(['PROBLEM'], restart('other'))
        # He was told: the next one is not
        self.assertEqual([], restart('third'))
        self.turn(2)
        self.assertEqual([], self.taken())
        self.turn(0)
        self.turn(2)
        self.turn(0)
        # Neither for a problem that is over
        self.assertEqual([], restart('other'))

    def test_contact_replaced_for_one_service_of_two(self):
        """The numbers start again from 0 with the process: the new message could have the same
        one as a message that is restored after it, and hide it."""
        objects = OBJECTS.replace('is_volatile             1', 'notification_interval   0')
        objects = objects.replace('max_check_attempts      3', '').replace(
            'active_checks_enabled   0', 'active_checks_enabled   0\n    max_check_attempts 1')
        contact = objects[objects.index('define contact'):].split('}')[0] + '}\n'
        objects = objects.replace('description     s\n', 'description     s\n    contacts    b\n')
        self.objects = objects + contact.replace('oncall', 'b')
        self.setUp()
        for name in ('trap', 's'):
            self.command('PROCESS_SERVICE_CHECK_RESULT;h;%s;2;x' % name)
        self.main_loop()
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data()))
        number = max(self.service('s').notifications_in_progress)
        self.objects = self.objects.replace('oncall', 'a')
        self.setUp()
        with mock.patch.object(Action, 'id', number):
            self.sched.restore_retention_data(data)
            self.main_loop()
        names = [self.sched.actions[a.id].contact.get_name()
                 for a in self.sched.get_to_run_checks(False, True)]
        self.assertEqual(['a', 'b'], sorted(names))

    def test_active_result_of_the_same_turn(self):
        """The answer of the poller replaced the event, that was lost."""
        service = self.service('trap')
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
        for (item, result, forced) in (
                (self.service('trap'), 'PROCESS_SERVICE_CHECK_RESULT;h;trap;1;passive %d',
                 'SCHEDULE_FORCED_SVC_CHECK;h;trap;%d'),
                (self.host, 'PROCESS_HOST_CHECK_RESULT;h;2;passive %d',
                 'SCHEDULE_FORCED_HOST_CHECK;h;%d')):
            for number in (1, 3):
                for i in range(number):
                    self.command(result % i)
                self.command(forced % time.time())
                self.main_loop()
                self.assertEqual('passive %d' % (number - 1), item.output)
                self.assertEqual([item], [self.sched.checks[c.id].ref
                                          for c in self.sched.get_to_run_checks(True, False)])
                item.checks_in_progress = []

    def service(self, name):
        return self.sched.services.find_srv_by_name_and_hostname('h', name)

    def told(self, *commands):
        """The messages that leave after a burst, in two turns."""
        for command in commands:
            self.command(command)
        messages = []
        for _ in range(2):
            self.main_loop()
            messages += ['%s %s' % (self.sched.actions[a.id].type, a.ref_name)
                         for a in self.messages()]
        return messages

    def messages(self):
        res = self.sched.get_to_run_checks(False, True)
        for a in res:
            a.ref_name = self.sched.actions[a.id].ref.get_full_name()
        return res

    def test_host_of_the_same_burst(self):
        """The first result of the service was read alone, before the one of the host: its message
        left although the host was DOWN, and its recovery was lost."""
        self.host.max_check_attempts = 1
        host = 'PROCESS_HOST_CHECK_RESULT;h;%d;x'
        trap = 'PROCESS_SERVICE_CHECK_RESULT;h;trap;%d;x'
        self.assertEqual(['PROBLEM h'], self.told(host % 2, trap % 2, trap % 2))
        self.assertEqual(['RECOVERY h'], self.told(host % 0, trap % 0, trap % 0))

        self.assertEqual(['PROBLEM h/trap'], self.told(trap % 2))
        self.assertEqual(['PROBLEM h'], self.told(host % 2))
        self.assertEqual(['RECOVERY h', 'RECOVERY h/trap'],
                         self.told(host % 0, trap % 0, trap % 0))

        # The host was DOWN when the service was read: its message waited for 30 minutes
        self.assertEqual(['PROBLEM h/trap'], self.told(host % 2, host % 0, trap % 2))
        self.assertEqual(['RECOVERY h/trap'], self.told(trap % 0))
        self.clear_logs()
        self.assertEqual(['PROBLEM h'], self.told(trap % 0, trap % 2, host % 0, host % 2))
        self.assertRegex(self.logs(), '(?s)HOST ALERT: h;DOWN.*SERVICE ALERT: h;trap;CRITICAL')

    def test_passive_host_is_not_checked(self):
        """Nobody can: that is why it is passive. Its check gave a false DOWN."""
        for in_checking in (False, True):
            self.host.last_state_update = 0
            if in_checking:
                # The poller has this one: the result of the service is read before the host
                self.service('trap').launch_check(time.time())
                self.sched.get_new_actions()
            for command in ('HOST_CHECK_RESULT;h;0', 'SERVICE_CHECK_RESULT;h;trap;1',
                            'SERVICE_CHECK_RESULT;h;trap;2'):
                self.command('PROCESS_%s;x' % command)
            for _ in range(2):
                self.main_loop()
                self.assertEqual([], self.sched.get_to_run_checks(True, False))

    def test_trigger(self):
        """The second result took the place of the value of the trigger, that was lost."""
        service = self.service('s')
        service.max_check_attempts = 5
        trigger = Trigger({'trigger_name': 't', 'code_src':
                           "critical(self, 'no') if 'bad' in self.output else ok(self, 'yes')\n"
                           "critical(self, 'no') if 'bad' in self.output else ok(self, 'yes')"})
        trigger.compile()
        service.triggers = [trigger]
        for number in (1, 2, 3):
            for output, value in (('bad', ('CRITICAL', 'no')), ('good', ('OK', 'yes'))):
                self.clear_logs()
                for _ in range(number):
                    self.command('PROCESS_SERVICE_CHECK_RESULT;h;s;0;%s' % output)
                for _ in range(2):
                    self.main_loop()
                self.assertEqual(value, (service.state, service.output))
                # Two values in one turn are one attempt
                self.assertEqual(output == 'bad', 'h;s;CRITICAL;SOFT;1;no' in self.logs())
                self.assertNotIn('SOFT;2;no', self.logs())

    def test_older_result_of_the_same_burst(self):
        """Two senders: the older result came last."""
        now = time.time()
        for (age, status) in ((10, 2), (20, 0)):
            self.sched.run_external_command(
                '[%d] PROCESS_SERVICE_CHECK_RESULT;h;s;%d;%d s ago' % (now - age, status, age))
        self.main_loop()
        self.assertEqual(('CRITICAL', '10 s ago'),
                         (self.service('s').state, self.service('s').output))
        self.assert_any_log_match("'h/s' is ignored: its date .* is before the last check")

    def test_reactionner_that_refuses_the_message(self):
        """Nobody was told of the problem: the recovery was sent alone."""
        for (failure, last) in ((HTTPNotReady('error 503'), []),
                                (HTTPException('cut'), ['RECOVERY']),
                                (None, ['RECOVERY'])):
            con = mock.Mock()
            con.post.side_effect = failure
            link = {'name': 'r', 'passive': True, 'con': con, 'reactionner_tags': ['None'],
                    'poller_tags': ['None'], 'active': True, 'last_connection': 0}
            self.sched.reactionners = {0: link}
            self.turn(2)
            self.sched.push_actions_to_passives_satellites()
            con.post.assert_called()
            self.turn(0)
            self.assertEqual(last, self.taken())

    def test_output_after_a_result(self):
        """It gave the state from before the result: the problem was over at once."""
        self.command('PROCESS_SERVICE_CHECK_RESULT;h;s;0;good')
        self.command('PROCESS_SERVICE_CHECK_RESULT;h;s;2;bad')
        self.command('PROCESS_SERVICE_OUTPUT;h;s;disk 2 is dead')
        self.command('PROCESS_SERVICE_OUTPUT;h;s;disk 3 is dead')
        self.command('PROCESS_HOST_CHECK_RESULT;h;2;bad')
        self.command('PROCESS_HOST_OUTPUT;h;no power')
        self.main_loop()
        service = self.service('s')
        self.assertEqual(('CRITICAL', 'disk 3 is dead'), (service.state, service.output))
        self.assertEqual(('DOWN', 'no power'), (self.host.state, self.host.output))


if __name__ == '__main__':
    unittest.main()
