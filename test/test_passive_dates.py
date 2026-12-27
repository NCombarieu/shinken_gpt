#!/usr/bin/env python

# The date of a passive result comes from its sender, and his clock can be wrong.

import time

from conf_from_text import ConfFromText, unittest

OBJECTS = """
define host{
    use                     gen-host
    host_name               h
    active_checks_enabled   0
}
define service{
    use                     gen-service
    host_name               h
    service_description     s
    active_checks_enabled   0
}
"""


class TestPassiveDates(ConfFromText):

    def setUp(self):
        self.load(OBJECTS)
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h')
        self.service = self.sched.services.find_srv_by_name_and_hostname('h', 's')
        self.items = ((self.host, 'PROCESS_HOST_CHECK_RESULT;h'),
                      (self.service, 'PROCESS_SERVICE_CHECK_RESULT;h;s'))
        self.clear_logs()

    def result(self, command, status, output, delay=0):
        self.sched.run_external_command(
            '[%d] %s;%d;%s' % (time.time() + delay, command, status, output))
        self.scheduler_loop(2, [])

    def test_code_1_is_down_for_a_host(self):
        """What the form of Thruk sends for DOWN: it is not the return code of a plugin."""
        for status, state in ((0, 'UP'), (1, 'DOWN'), (0, 'UP'), (2, 'DOWN'), (3, 'DOWN')):
            time.sleep(60)
            self.result('PROCESS_HOST_CHECK_RESULT;h', status, 'result %d' % status)
            self.assertEqual((state, 'result %d' % status), (self.host.state, self.host.output))
            self.assertIn('PASSIVE HOST CHECK: h;%d;result' % status, self.logs())
        # An active check keeps the meaning of the plugins
        time.sleep(60)
        self.scheduler_loop(1, [[self.host, 1, 'slow']])
        self.assertEqual(('UP', 'slow'), (self.host.state, self.host.output))

    def test_date_in_the_future(self):
        for item, command in self.items:
            self.result(command, 0, 'fine', 10 * 24 * 3600)
            self.assertEqual('fine', item.output)
            self.assertLessEqual(item.last_chk, time.time())
            self.assertRegex(self.logs(), "WARNING.*A passive result of the %s '%s' comes from the "
                                          "future" % (item.my_type, item.get_full_name()))
            # The next ones are not lost
            time.sleep(60)
            self.result(command, 2, 'broken')
            self.assertEqual('broken', item.output)
            self.assertAlmostEqual(time.time(), item.last_chk, delta=5)
            self.assertNotEqual(0, item.state_id)
            self.assertNotIn('is ignored', self.logs())

    def test_sender_that_is_always_in_the_future(self):
        """Each result is used, and there is not a line for each one."""
        for item, command in self.items:
            for i in range(5):
                self.result(command, i % 2 * 2, 'result %d' % i, 7200)
                self.assertEqual('result %d' % i, item.output)
        self.assertEqual(2, self.logs().count('comes from the future'))

    def test_small_difference(self):
        """The clocks of two machines are never the same: nothing to say, nothing is lost."""
        for item, command in self.items:
            self.result(command, 0, 'one', 3)
            self.assertLessEqual(item.last_chk, time.time())
            self.result(command, 0, 'two', 2)
            self.result(command, 0, 'three', 0)
            self.assertEqual('three', item.output)
        self.assertNotIn('A passive result', self.logs())

    def test_old_result(self):
        for item, command in self.items:
            self.result(command, 0, 'new')
            for _ in range(3):
                self.result(command, 2, 'old', -30)
            self.assertEqual(('new', 0), (item.output, item.state_id))
            self.assertRegex(self.logs(), "WARNING.*A passive result of the %s '%s' is ignored: "
                                          "its date" % (item.my_type, item.get_full_name()))
        self.assertEqual(2, self.logs().count('is ignored'))

    def test_last_check_in_the_future(self):
        """From the retention of a version that kept such a date, or before a clock change."""
        for item, command in self.items:
            item.last_chk = int(time.time()) + 10 * 24 * 3600
            self.result(command, 2, 'broken')
            self.assertEqual('broken', item.output)
            self.assertLessEqual(item.last_chk, time.time())

    def test_passive_checks_disabled(self):
        for item, command in self.items:
            item.passive_checks_enabled = False
            self.result(command, 2, 'broken', 7200)
            self.assertEqual('PENDING', item.state)
        self.assertNotIn('A passive result', self.logs())


if __name__ == '__main__':
    unittest.main()
