#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.

#
# This file is used to test the syntax of the business rules (bp_rule)
#

import io
import os
import re
import tempfile

from shinken_test import *
from shinken.dependencynode import DependencyNodeFactory
from shinken.macroresolver import MacroResolver

HERE = os.path.dirname(os.path.abspath(__file__))
DOC = os.path.join(HERE, '..', 'doc', 'admin', '21-business-rules.md')

# Rule -> what the error must tell
BAD_RULES = {
    '': 'is empty',
    '()': 'empty parentheses',
    '!': 'has no element',
    'srv-a,HTTP | ( )': 'empty parentheses',
    'srv-a & srv-b | srv-c': 'mixes & and |',
    'srv-a | (srv-b & srv-c | srv-a)': "'srv-b & srv-c | srv-a' mixes & and |",
    'srv-a & (srv-b': "'(' without ')'",
    'srv-a & (srv-b | (srv-c)': "'(' without ')'",
    'srv-a & srv-b)': "')' without '('",
    'srv-a (srv-b)': "no operator between 'srv-a' and '('",
    '(srv-a) (srv-b)': 'no operator between two elements',
    '(srv-a) srv-b': 'no operator between two elements',
    'srv-a & srv-b!': "'!' at a wrong position",
    'srv-a,HTTP,extra': 'too many commas',
    'g:web,HTTPS,extra': 'too many commas',
    '2 of: srv-a,HTTP,srv-b,HTTP,srv-c,HTTP': 'too many commas',
    'srv-a & srv-z': 'unknown host srv-z',
}

# Rule -> number of hosts and services it must watch
GOOD_RULES = {
    'srv-a': 1,
    ' srv-a , HTTP ': 1,
    ',HTTP': 1,
    '(srv-a)': 1,
    '((srv-a) & ((srv-b)))': 2,
    '(srv-a & srv-b) | srv-c': 3,
    'srv-a & (srv-b | (srv-c & !srv-a,HTTP))': 4,
    '!(srv-a | !srv-b)': 2,
    '! g:web': 2,
    '1 of: srv-a | srv-b & srv-c': 3,
    '(2 of: srv-a & srv-b & srv-c) & srv-web-01': 4,
    '-1 of: g:web': 2,
}

# The rules of the documentation
DOC_RULES = {
    '(srv-web-01,HTTPS | srv-web-02,HTTPS) & srv-bdd-01,MySQL': 3,
    '2 of: srv-a,HTTP & srv-b,HTTP & srv-c,HTTP': 3,
    '2 of: g:web,HTTPS': 2,
    'g:web,HTTPS': 2,
    'r:^srv-web-[0-9]+,HTTPS': 2,
    'l:prod,HTTPS': 2,
    't:serveur-linux,HTTPS': 2,
    'srv-web-01 | srv-web-02': 2,
    '$HOSTNAME$,HTTPS & $HOSTNAME$,Charge': 2,
}


class TestBusinessRulesSyntax(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_business_rules_syntax.cfg')
        self.host = self.sched.hosts.find_by_name('srv-a')

    def eval_rule(self, rule, running=False):
        fact = DependencyNodeFactory(self.host)
        return fact.eval_cor_pattern(rule, self.sched.hosts, self.sched.services, running)

    def test_bad_rules(self):
        for (rule, error) in BAD_RULES.items():
            node = self.eval_rule(rule)
            node.list_all_elements()
            self.assertFalse(node.is_valid(), rule)
            self.assertEqual(1, len(node.configuration_errors), (rule, node.configuration_errors))
            self.assertIn(error, node.configuration_errors[0])
            # A macro modulation can make a rule wrong at run time
            with self.assertRaises(Exception) as raised:
                self.eval_rule(rule, running=True)
            self.assertIn(error, str(raised.exception))

    def test_good_rules(self):
        for (rule, nb_elements) in GOOD_RULES.items():
            for running in (False, True):
                node = self.eval_rule(rule, running)
                self.assertTrue(node.is_valid(), (rule, node.configuration_errors))
                self.assertEqual(nb_elements, len(node.list_all_elements()), rule)
                self.assertIn(node.get_state(), (0, 1, 2), rule)

    # Not a real problem: the other elements are still watched
    def test_operator_without_element(self):
        for rule in ('srv-a & srv-b &', '| srv-a | srv-b', 'srv-a & & srv-b'):
            with self.assertLogs(logger, 'WARNING') as logs:
                node = self.eval_rule(rule)
            self.assertTrue(node.is_valid())
            self.assertEqual(2, len(node.list_all_elements()))
            self.assertEqual(1, len(logs.output))
            self.assertIn("[srv-a] Business rule '%s' has an operator without element" % rule,
                          logs.output[0])

    def test_rules_of_the_documentation(self):
        with io.open(DOC, encoding='utf-8') as f:
            page = f.read().replace('\\|', '|')
        web = self.sched.hosts.find_by_name('srv-web-01').get_data_for_checks()
        for (rule, nb_elements) in DOC_RULES.items():
            self.assertIn(rule, page)
            node = self.eval_rule(MacroResolver().resolve_simple_macros_in_string(rule, web))
            self.assertTrue(node.is_valid(), (rule, node.configuration_errors))
            self.assertEqual(nb_elements, len(node.list_all_elements()), rule)
        # Do not forget a new one. "…" is not a real rule.
        for rule in (re.findall(r'bp_rule!([^`\n]+)', page) +
                     re.findall(r'`(\d[^`]* of: [^`]+)`', page)):
            if '…' not in rule:
                self.assertIn(rule, DOC_RULES)


class TestBusinessRulesConf(ShinkenTest):

    # Each test loads its own configuration
    def setUp(self):
        pass

    def load_rules(self, rules):
        with io.open(os.path.join(HERE, 'etc/shinken_business_rules_syntax.cfg')) as f:
            conf = f.read().replace('cfg_file=', 'cfg_file=%s/etc/' % HERE)
        with tempfile.TemporaryDirectory() as tmp_dir:
            objects = os.path.join(tmp_dir, 'rules.cfg')
            with io.open(objects, 'w') as f:
                for (i, rule) in enumerate(rules):
                    f.write(u'define service {\n  use generic\n  host_name srv-a\n'
                            u'  service_description rule-%d\n  check_command bp_rule!%s\n}\n'
                            u'define host {\n  use serveur-linux\n  host_name host-%d\n'
                            u'  check_command bp_rule!%s\n}\n' % (i, rule, i, rule))
            path = os.path.join(tmp_dir, 'shinken.cfg')
            with io.open(path, 'w') as f:
                f.write(conf + u'cfg_file=%s\n' % objects)
            self.setup_with_file(path)
        for b in self.broks:
            b.prepare()
        return [b.data['log'] for b in self.broks if b.type == 'log']

    # The arbiter must tell which host or service is wrong, and not crash
    def test_bad_rules(self):
        logs = self.load_rules(BAD_RULES)
        self.assertFalse(self.conf.conf_is_correct)
        for (i, error) in enumerate(BAD_RULES.values()):
            for name in ('rule-%d:' % i, '[host::host-%d]' % i):
                self.assertEqual(1, len([l for l in logs if name in l and error in l]),
                                 (name, error))

    def test_good_rules(self):
        self.load_rules([rule for rule in GOOD_RULES if rule != ',HTTP'])
        self.assertTrue(self.conf.conf_is_correct)


if __name__ == '__main__':
    unittest.main()
