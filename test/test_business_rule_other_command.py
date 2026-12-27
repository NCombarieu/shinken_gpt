#!/usr/bin/env python

# The object of a business rule can also have a real command: a poller launches it.

import time

from conf_from_text import ConfFromText, unittest

OBJECTS = """
define command{
    command_name    real
    command_line    /bin/real
}
define command{
    command_name    internal
    command_line    _internal_unknown
}
define checkmodulation{
    checkmodulation_name    always
    check_period            24x7
    check_command           real
}
define host{
    use                 gen-host
    host_name           h
}
define host{
    use                 gen-host
    host_name           rule
    check_command       bp_rule!h
    check_interval      5
}
define host{
    use                         gen-host
    host_name                   maintenance
    check_command               bp_rule!h
    maintenance_checks_enabled  1
    maintenance_check_command   real
    maintenance_check_interval  5
}
define host{
    use                 gen-host
    host_name           modulation
    check_command       bp_rule!h
    checkmodulations    always
}
define host{
    use                 gen-host
    host_name           unknown
    check_command       internal
}
"""


class TestBusinessRuleOtherCommand(ConfFromText):

    def setUp(self):
        self.load(OBJECTS)
        self.assert_correct()

    def launch(self, name, variant='state'):
        """Launch a check and return it, with what the pollers get."""
        host = self.sched.hosts.find_by_name(name)
        host.checks_in_progress = []
        host.launch_check(time.time() - 1, force=True, check_variant=variant)
        self.sched.checks.clear()
        self.sched.get_new_actions()
        check = host.checks_in_progress[0]
        self.sched.checks = {check.id: check}
        self.sched.manage_internal_checks()
        polled = self.sched.get_to_run_checks(True, False, worker_name='tester')
        self.sched.consume_results()
        return host, check, [c.command for c in polled]

    def test_rule(self):
        host, check, polled = self.launch('rule')
        self.assertTrue(check.internal)
        self.assertEqual(('UP', []), (host.state, polled))

    def test_command_changed(self):
        self.sched.run_external_command(
            '[%d] CHANGE_HOST_CHECK_COMMAND;rule;real' % time.time())
        host, check, polled = self.launch('rule')
        self.assertEqual(('PENDING', ['/bin/real']), (host.state, polled))

    def test_maintenance_check(self):
        self.assertEqual(['/bin/real'], self.launch('maintenance', 'maintenance')[2])
        self.assertEqual([], self.launch('maintenance')[2])

    def test_check_modulation(self):
        self.assertEqual(['/bin/real'], self.launch('modulation')[2])

    def test_unknown_internal_command(self):
        """An error of the check, not of the scheduler."""
        host, check, polled = self.launch('unknown')
        self.assertEqual((3, 'Unknown internal command: _internal_unknown', []),
                         (check.exit_status, check.output, polled))
        self.assertEqual('DOWN', host.state)


if __name__ == '__main__':
    unittest.main()
