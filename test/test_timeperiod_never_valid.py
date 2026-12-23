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
