#!/usr/bin/env python

# The message about old results gives the real threshold, and the time after it.

import time

from conf_from_text import ConfFromText, unittest

PASSIVE = """
    active_checks_enabled   0
    check_freshness         1
    freshness_threshold     3600
"""
OBJECTS = """
define host{
    use                     gen-host
    host_name               h
%s}
define service{
    use                     gen-service
    host_name               h
    service_description     s
%s}
""" % (PASSIVE, PASSIVE)


class TestFreshnessLog(ConfFromText):

    def setUp(self):
        self.load(OBJECTS, params='additional_freshness_latency=15\n')
        self.assert_correct()
        self.items = (
            (self.sched.hosts.find_by_name('h'), "host 'h'", 'host'),
            (self.sched.services.find_srv_by_name_and_hostname('h', 's'),
             "service 's' on host 'h'", 'service'))

    def freshness(self, item):
        self.clear_logs()
        item.checks_in_progress = []
        item.do_check_freshness()
        return len(item.checks_in_progress)

    def test_old_result(self):
        for item, name, kind in self.items:
            self.scheduler_loop(1, [[item, 0, 'fine']])
            item.last_state_update = time.time() - 3610
            self.assertEqual(0, self.freshness(item))
            item.last_state_update = time.time() - 3615 - 62
            self.assertEqual(1, self.freshness(item))
            self.assertIn("The results of %s are stale by 0d 0h 1m 2s (threshold=0d 1h 0m 15s).  "
                          "I'm forcing an immediate check of the %s." % (name, kind), self.logs())

    def test_no_result_yet(self):
        for item, name, kind in self.items:
            self.assertEqual(1, self.freshness(item))
            self.assertIn("The %s has no result yet (threshold=0d 1h 0m 15s).  I'm forcing an "
                          "immediate check of the %s." % (name, kind), self.logs())
            self.assertNotIn('stale by', self.logs())


if __name__ == '__main__':
    unittest.main()
