#!/usr/bin/env python

"""$STATUS$ and $SHORTSTATUS$ of an object with a business rule say the state that it takes."""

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
    %(modulation)s
}
define service{
    use                     gen-service
    host_name               h1
    service_description     shop
    check_command           bp_rule!h1,web
    max_check_attempts      1
    %(modulation)s
}
"""
MODULATION = """
define resultmodulation{
    resultmodulation_name   other
    exit_codes_match        %d
    exit_code_modulation    %d
}
"""


class TestBusinessRuleHostStatus(ConfFromText):

    def check(self, params, expected, modulation=None, name='cluster'):
        objects = OBJECTS % {'modulation': 'resultmodulations other' if modulation else ''}
        self.load(objects + (MODULATION % modulation if modulation else ''), params)
        self.assert_correct()
        item = (self.sched.hosts.find_by_name(name) or
                self.sched.services.find_srv_by_name_and_hostname('h1', name))
        web = self.sched.services.find_srv_by_name_and_hostname('h1', 'web')
        found = []
        for status in (0, 1, 2, 3):
            self.scheduler_loop(1, [[web, status, 'x']], verbose=False)
            item.launch_check(0, force=True)
            self.sched.get_new_actions()
            self.sched.manage_internal_checks()
            self.sched.consume_results()
            macros = MacroResolver().resolve_simple_macros_in_string(
                '$STATUS$ $SHORTSTATUS$', item.get_data_for_checks())
            self.assertEqual('%s %s' % (item.state, item.state[0]), macros)
            found.append(item.state)
        self.assertEqual(expected, found)

    def test_a_warning_is_up(self):
        self.check('', ['UP', 'UP', 'DOWN', 'DOWN'])

    def test_a_warning_is_down_with_the_aggressive_checks(self):
        self.check('use_aggressive_host_checking=1\n', ['UP', 'DOWN', 'DOWN', 'DOWN'])

    def test_with_a_resultmodulation(self):
        self.check('', ['UP', 'DOWN', 'DOWN', 'DOWN'], modulation=(1, 2))
        self.check('', ['UP', 'UP', 'UP', 'DOWN'], modulation=(2, 0))

    def test_service_with_a_resultmodulation(self):
        self.check('', ['OK', 'WARNING', 'CRITICAL', 'UNKNOWN'], name='shop')
        self.check('', ['OK', 'OK', 'CRITICAL', 'UNKNOWN'], modulation=(1, 0), name='shop')


if __name__ == '__main__':
    unittest.main()
