#!/usr/bin/env python

"""$STATUS$ and $SHORTSTATUS$ of a host with a business rule say the state that the host takes."""

from conf_from_text import ConfFromText, unittest
from shinken.macroresolver import MacroResolver

OBJECTS = """
define host{
    use                     gen-host
    host_name               h1
}
define service{
    use                     gen-service
    host_name               h1
    service_description     web
    max_check_attempts      1
}
define host{
    use                     gen-host
    host_name               cluster
    check_command           bp_rule!h1,web
    max_check_attempts      1
}
"""


class TestBusinessRuleHostStatus(ConfFromText):

    def check(self, params, expected):
        self.load(OBJECTS, params)
        self.assert_correct()
        cluster = self.sched.hosts.find_by_name('cluster')
        web = self.sched.services.find_srv_by_name_and_hostname('h1', 'web')
        found = []
        for status in (0, 1, 2, 3):
            self.scheduler_loop(1, [[web, status, 'x']], verbose=False)
            cluster.launch_check(0)
            self.sched.manage_internal_checks()
            self.sched.consume_results()
            macros = MacroResolver().resolve_simple_macros_in_string(
                '$STATUS$ $SHORTSTATUS$', cluster.get_data_for_checks())
            self.assertEqual('%s %s' % (cluster.state, cluster.state[0]), macros)
            found.append(cluster.state)
        self.assertEqual(expected, found)

    def test_a_warning_is_up(self):
        self.check('', ['UP', 'UP', 'DOWN', 'DOWN'])

    def test_a_warning_is_down_with_the_aggressive_checks(self):
        self.check('use_aggressive_host_checking=1\n', ['UP', 'DOWN', 'DOWN', 'DOWN'])


if __name__ == '__main__':
    unittest.main()
