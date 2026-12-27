#!/usr/bin/env python
"""A period without any future valid time is legal and must not stop the scheduler.

``get_next_valid_time_from_t()`` answers ``None`` for such a period. Python 2
compared it with numbers without a word, Python 3 raises a ``TypeError``.
"""

import os
import sys
import time
import unittest
from unittest import mock

from shinken_test import ShinkenTest
from shinken.notification import Notification

MODULES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'modules')
if MODULES_DIR not in sys.path:
    sys.path.append(MODULES_DIR)


class TestTimeperiodNeverValid(ShinkenTest):

    def setUp(self):
        # Includes a first sched.schedule() of all the hosts and services
        self.setup_with_file('etc/shinken_timeperiod_never_valid.cfg')

    def get_items(self, host_name):
        host = self.sched.hosts.find_by_name(host_name)
        svc = self.sched.services.find_srv_by_name_and_hostname(host_name, 'service')
        return [host, svc]

    def send_results(self, host_name, code, loops=1):
        """Passive results: they come at any time, whatever the check period"""
        for _ in range(loops):
            now = int(time.time())
            for cmd in ('PROCESS_HOST_CHECK_RESULT;%s;%d;out' % (host_name, code),
                        'PROCESS_SERVICE_CHECK_RESULT;%s;service;%d;out' % (host_name, code)):
                self.sched.run_external_command('[%d] %s' % (now, cmd))
            # No active check is waiting here: only the scheduler jobs of a normal loop
            self.scheduler_loop(1, [], do_sleep=True, verbose=False)

    def test_no_check_is_scheduled(self):
        self.assertTrue(self.conf.conf_is_correct)
        for item in self.get_items('host_none') + self.get_items('host_past'):
            self.assertIsNone(item.next_chk)
            self.assertIsNone(item.next_maintenance_chk)
            self.assertEqual([], item.checks_in_progress)
            # The next calls start from this None value
            item.schedule()
            self.assertIsNone(item.next_chk)
        self.sched.get_new_actions()
        refs = set(c.ref.get_full_name() for c in self.sched.checks.values())
        self.assertEqual({'host_silent', 'host_silent/service'}, refs)

    def test_check_results_do_not_stop_the_scheduler(self):
        for host_name in ('host_none', 'host_past'):
            host, svc = self.get_items(host_name)
            self.send_results(host_name, 0, loops=3)
            self.assertEqual('UP', host.state)
            self.assertEqual('OK', svc.state)
            self.assertIsNone(host.next_chk)
            self.assertIsNone(svc.next_chk)

    def test_not_scheduled_is_logged_once(self):
        host = self.get_items('host_past')[0]
        host.next_chk = 0
        with mock.patch('shinken.objects.schedulingitem.logger') as logger:
            host.schedule_state_check()
            host.schedule_state_check()
        self.assertEqual(1, logger.warning.call_count)
        self.assertIn('host_past', logger.warning.call_args[0])
        self.assertIn('past', logger.warning.call_args[0])

    def test_not_scheduled_on_purpose_is_not_a_warning(self):
        host = self.get_items('host_none')[0]
        host.next_chk = 0
        with mock.patch('shinken.objects.schedulingitem.logger') as logger:
            host.schedule_state_check()
            host.schedule_state_check()
        self.assertEqual(0, logger.warning.call_count)
        self.assertEqual(1, logger.info.call_count)

    def test_no_notification_is_created(self):
        for host_name in ('host_none', 'host_past'):
            host, svc = self.get_items(host_name)
            self.send_results(host_name, 0, loops=2)
            self.send_results(host_name, 2, loops=3)
            self.assertEqual(('DOWN', 'HARD'), (host.state, host.state_type))
            self.assertEqual(('CRITICAL', 'HARD'), (svc.state, svc.state_type))
            for item in (host, svc):
                self.assertEqual({}, item.notifications_in_progress)
            self.send_results(host_name, 0, loops=2)
            self.assertEqual('UP', host.state)
            for item in (host, svc):
                self.assertEqual({}, item.notifications_in_progress)
                self.assertEqual(0, item.current_notification_number)
        self.assertEqual([], [a for a in self.sched.actions.values() if a.is_a == 'notification'])
        self.assert_no_log_match('NOTIFICATION')

    def test_recovery_after_the_end_of_the_period_resets_the_counter(self):
        host = self.get_items('host_past')[0]
        host.current_notification_number = 3
        host.create_notifications('RECOVERY')
        self.assertEqual(0, host.current_notification_number)
        self.assertEqual({}, host.notifications_in_progress)

    def test_problem_never_notified_is_logged(self):
        with mock.patch('shinken.objects.schedulingitem.logger') as logger:
            self.get_items('host_none')[0].create_notifications('PROBLEM')
            self.assertEqual(0, logger.warning.call_count)
            self.get_items('host_past')[0].create_notifications('PROBLEM')
            self.assertEqual(1, logger.warning.call_count)

    def test_notification_without_time_to_go(self):
        host = self.get_items('host_silent')[0]
        notif = Notification('PROBLEM', 'scheduled', 'VOID', None, host, None, None)
        self.assertFalse(notif.is_launchable(time.time()))
        self.sched.add(notif)
        self.sched.scatter_master_notifications()
        self.sched.get_to_run_checks(False, True)
        # A change of the system clock does not touch it either
        self.sched.sched_daemon.compensate_system_time_change(3600)
        self.assertIsNone(notif.t_to_go)

    def test_scheduled_when_the_system_clock_changes(self):
        """Nothing is lost, and nothing stays at its old time."""
        now = int(time.time())
        host, svc = self.get_items('host_none')
        host.schedule(force=True, force_time=now + 100)
        svc.launch_check(now, force=True)
        svc.launch_check(now, force=True, check_variant='maintenance')
        notif = Notification('PROBLEM', 'scheduled', 'VOID', None, host, None, now + 200)
        notif.blocked_at = now - 100
        notif.free_since = now - 90
        self.sched.add(notif)
        self.sched.get_new_actions()
        checks = [host.get_checks_in_progress('state')[0], svc.get_checks_in_progress('state')[0],
                  svc.get_checks_in_progress('maintenance')[0]]
        checks[1].dependency_check = True
        svc.next_chk = svc.next_maintenance_chk = None
        for difference in (3600, -7200):
            expected = [item.t_to_go + difference for item in checks + [notif]]
            self.sched.sched_daemon.compensate_system_time_change(difference)
            self.assertEqual(expected, [item.t_to_go for item in checks + [notif]])
            self.assertEqual({'scheduled'}, {item.status for item in checks + [notif]})
            self.assertEqual((notif.t_to_go, notif.t_to_go - 300, notif.t_to_go - 290),
                             (notif.due_at, notif.blocked_at, notif.free_since))
        self.assertEqual(checks[0].t_to_go, host.next_chk)
        self.assertEqual(checks[2].t_to_go, svc.next_maintenance_chk)
        self.assertIsNone(svc.next_chk)

    def test_contact_that_wants_nothing_needs_no_period(self):
        self.assertTrue(self.conf.conf_is_correct)
        for item in self.get_items('host_silent'):
            self.assertEqual({'silent_contact', 'very_silent_contact'},
                             set(c.contact_name for c in item.contacts))
        self.send_results('host_silent', 0, loops=2)
        self.send_results('host_silent', 2, loops=3)
        host, svc = self.get_items('host_silent')
        self.assertEqual(('DOWN', 'HARD'), (host.state, host.state_type))
        # The problem exists, but nobody is notified about it
        self.assertEqual(1, len(host.notifications_in_progress))
        self.send_results('host_silent', 0, loops=2)
        # Same for the service alone, the state of its host does not hide it
        self.sched.run_external_command(
            '[%d] PROCESS_SERVICE_CHECK_RESULT;host_silent;service;2;out' % time.time())
        self.scheduler_loop(2, [], do_sleep=True, verbose=False)
        self.assertEqual(('CRITICAL', 'HARD'), (svc.state, svc.state_type))
        self.assertEqual(1, len(svc.notifications_in_progress))
        self.assert_no_log_match('NOTIFICATION')

    def test_livestatus_shows_no_next_check(self):
        # One object without a next check must not break the queries on all of them
        from livestatus.mapping import livestatus_attribute_map
        for item, table in zip(self.get_items('host_none'), ('Host', 'Service')):
            next_check = livestatus_attribute_map[table]['next_check']['function']
            self.assertEqual(0, next_check(item, None))

    def test_forced_check_ignores_the_period(self):
        host = self.get_items('host_none')[0]
        now = int(time.time())
        host.schedule(force=True, force_time=now)
        self.assertEqual(now, host.next_chk)
        self.assertEqual(1, len(host.get_checks_in_progress('state')))


if __name__ == '__main__':
    unittest.main()
