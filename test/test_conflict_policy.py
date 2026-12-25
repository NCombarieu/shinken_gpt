#!/usr/bin/env python

# Two objects with the same name: a warning, or an error if conflict_policy is
# strict.

import re

from shinken_test import ShinkenTest, unittest
from conf_from_text import ConfFromText


class TestStrictConflictPolicy(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_conflict_policy.cfg')

    def test_conflict_policy(self):
        self.assertFalse(self.conf.conf_is_correct)
        [b.prepare() for b in self.broks]
        logs = [b.data['log'] for b in self.broks if b.type == 'log']
        for name in ('host name test_host_conflict', 'host name template_conflict',
                     'service name test_host_specific/test_service_conflict',
                     'service name test_host_specific/ZE-SERVICE'):
            self.assertEqual(1, len([log for log in logs if re.search(
                'ERROR.*duplicate ' + name + ' in .*test_specific.cfg:', log)]), name)


class TestConflictPolicies(ConfFromText):

    OBJECTS = """
define %(kind)s{
    use                 gen-host
    %(kind)s_name       same
    alias               one
    %(order)s
}
define %(kind)s{
    use                 gen-host
    %(kind)s_name       same
    alias               two
}
"""

    def load_twice(self, kind='host', order='', policy=''):
        self.load(self.OBJECTS % {'kind': kind, 'order': order}
                  + "define host{\n use gen-host\n host_name h1\n}\n", policy)

    def test_loose_by_default(self):
        for policy in ('', 'conflict_policy=loose\n'):
            self.load_twice(policy=policy)
            self.assert_correct()
            self.assertEqual('two', self.conf.hosts.find_by_name('same').alias)
            self.assertIn('duplicate host name same', self.logs())

    def test_strict(self):
        for kind in ('host', 'hostgroup', 'timeperiod', 'module', 'contactgroup'):
            self.load_twice(kind, policy='conflict_policy=strict\n')
            self.assert_refused('duplicate %s name same' % kind, 'test.cfg:8')

    def test_strict_with_definition_order(self):
        self.load_twice(order='definition_order 50', policy='conflict_policy=strict\n')
        self.assert_correct()
        self.assertEqual('one', self.conf.hosts.find_by_name('same').alias)

    def test_unknown_policy(self):
        self.load_twice(policy='conflict_policy=hard\n')
        self.assert_refused('conflict_policy', "'hard'")


if __name__ == '__main__':
    unittest.main()
