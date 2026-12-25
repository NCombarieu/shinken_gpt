#!/usr/bin/env python
# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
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
# This file is used to test reading and processing of config files
#

from __future__ import print_function
from __future__ import absolute_import
import io
import os
import tempfile

from shinken_test import *
from shinken.complexexpression import ComplexExpressionFactory
from shinken.objects.host import Host, Hosts
from shinken.objects.hostgroup import Hostgroup, Hostgroups

HERE = os.path.dirname(os.path.abspath(__file__))


class TestComplexHostgroups(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_complex_hostgroups.cfg')

    def get_svc(self):
        return self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")

    def find_service(self, name, desc):
        return self.sched.services.find_srv_by_name_and_hostname(name, desc)

    def find_host(self, name):
        return self.sched.hosts.find_by_name(name)

    def find_hostgroup(self, name):
        return self.sched.hostgroups.find_by_name(name)

    # check if service exist in hst, but NOT in others
    def srv_define_only_on(self, desc, hsts):
        r = True
        # first hsts
        for h in hsts:
            svc = self.find_service(h.host_name, desc)
            if svc is None:
                print("Error: the host %s is missing service %s!!" % (h.host_name, desc))
                r = False

        for h in self.sched.hosts:
            if h not in hsts:
                svc = self.find_service(h.host_name, desc)
                if svc is not None:
                    print("Error: the host %s got the service %s!!" % (h.host_name, desc))
                    r = False
        return r

    def test_complex_hostgroups(self):
        print(self.sched.services.items)
        svc = self.get_svc()
        print("Service", svc)
        #print self.conf.hostgroups

        # All our hosts
        test_linux_web_prod_0 = self.find_host('test_linux_web_prod_0')
        test_linux_web_qual_0 = self.find_host('test_linux_web_qual_0')
        test_win_web_prod_0 = self.find_host('test_win_web_prod_0')
        test_win_web_qual_0 = self.find_host('test_win_web_qual_0')
        test_linux_file_prod_0 = self.find_host('test_linux_file_prod_0')

        hg_linux = self.find_hostgroup('linux')
        hg_web = self.find_hostgroup('web')
        hg_win = self.find_hostgroup('win')
        hg_file = self.find_hostgroup('file')
        print("HG Linux", hg_linux)
        for h in hg_linux:
            print("H", h.get_name())

        self.assertIn(test_linux_web_prod_0, hg_linux.members)
        self.assertNotIn(test_linux_web_prod_0, hg_file.members)
        self.assertIn(test_linux_web_prod_0, hg_web.members)
        self.assertIn(test_win_web_prod_0, hg_web.members)
        self.assertIn(test_win_web_prod_0, hg_win.members)

        # First the service define for linux only
        svc = self.find_service('test_linux_web_prod_0', 'linux_0')
        print("Service Linux only", svc.get_dbg_name())
        r = self.srv_define_only_on('linux_0', [test_linux_web_prod_0, test_linux_web_qual_0, test_linux_file_prod_0])
        self.assertEqual(True, r)

        print("Service Linux,web")
        r = self.srv_define_only_on('linux_web_0', [test_linux_web_prod_0, test_linux_web_qual_0, test_linux_file_prod_0, test_win_web_prod_0, test_win_web_qual_0])
        self.assertEqual(True, r)

        ### Now the real complex things :)
        print("Service Linux&web")
        r = self.srv_define_only_on('linux_AND_web_0', [test_linux_web_prod_0, test_linux_web_qual_0])
        self.assertEqual(True, r)

        print("Service Linux|web")
        r = self.srv_define_only_on('linux_OR_web_0', [test_linux_web_prod_0, test_linux_web_qual_0, test_win_web_prod_0, test_win_web_qual_0, test_linux_file_prod_0])
        self.assertEqual(True, r)

        print("(linux|web),file")
        r = self.srv_define_only_on('linux_OR_web_PAR_file0', [test_linux_web_prod_0, test_linux_web_qual_0, test_win_web_prod_0, test_win_web_qual_0, test_linux_file_prod_0, test_linux_file_prod_0])
        self.assertEqual(True, r)

        print("(linux|web)&prod")
        r = self.srv_define_only_on('linux_OR_web_PAR_AND_prod0', [test_linux_web_prod_0, test_win_web_prod_0, test_linux_file_prod_0])
        self.assertEqual(True, r)

        print("(linux|web)&(*&!prod)")
        r = self.srv_define_only_on('linux_OR_web_PAR_AND_NOT_prod0', [test_linux_web_qual_0, test_win_web_qual_0])
        self.assertEqual(True, r)

        print("Special minus problem")
        r = self.srv_define_only_on('name-with-minus-in-it', [test_linux_web_prod_0])
        self.assertEqual(True, r)

        print("(linux|web)&prod AND not test_linux_file_prod_0")
        r = self.srv_define_only_on('linux_OR_web_PAR_AND_prod0_AND_NOT_test_linux_file_prod_0', [test_linux_web_prod_0, test_win_web_prod_0])
        self.assertEqual(True, r)

        print("win&((linux|web)&prod) AND not test_linux_file_prod_0")
        r = self.srv_define_only_on('WINDOWS_AND_linux_OR_web_PAR_AND_prod0_AND_NOT_test_linux_file_prod_0', [test_win_web_prod_0])
        self.assertEqual(True, r)


# Groups: linux(l1,l2) win(w1,w2) old(l2,w2) void()
EXPRESSIONS = {
    'linux': 'l1 l2',
    'linux,win': 'l1 l2 w1 w2',
    'linux|void, , old,': 'l1 l2 w2',
    'linux&old': 'l2',
    'linux + old': 'l2',
    'linux&void': '',
    '*': 'l1 l2 w1 w2',
    '(linux)': 'l1 l2',
    # The & comes first
    'linux&old,win': 'l2 w1 w2',
    'win,linux&old': 'l2 w1 w2',
    '(win,linux)&old': 'l2 w2',
    'old&(win|linux)': 'l2 w2',
    # Negations
    'linux,!old': 'l1',
    '!old,linux': 'l1',
    'linux&!old': 'l1',
    'linux&old,win,!old': 'w1',
    'linux,!(win,old)': 'l1',
    'linux & ! (win & old)': 'l1 l2',
    '*&!linux': 'w1 w2',
    '*,!linux,!old': 'w1',
    '*&!linux&!old': 'w1',
    '*,!linux&!old': 'w1',
    'linux&(!old)': 'l1',
    'linux&(!win&!old)': 'l1',
    'linux&!(!old)': 'l2',
    '!(!linux)': 'l1 l2',
}

# Expression -> what the error must tell
BAD_EXPRESSIONS = {
    '(linux,win': "a '(' without ')'",
    'linux,win)': "a ')' without '('",
    'linux(win)': "no operator before '('",
    '(linux)win': "no operator before 'win'",
    'linux,()': 'without element',
    'linux,!': "a '!' without element",
    '!old': 'only hosts to remove',
    '!linux&!old': 'only hosts to remove',
}

UNKNOWN_GROUPS = ('nope|linux', 'linux&nope', 'linux,!nope', 'linux,!(old,nope)')


class TestComplexExpressions(unittest.TestCase):

    def setUp(self):
        groups = {'linux': 'l1,l2', 'win': 'w1,w2', 'old': 'l2,w2', 'void': ''}
        self.hosts = Hosts([Host({'host_name': name}) for name in ('l1', 'l2', 'w1', 'w2')])
        for host in self.hosts:
            host.tags = [name for name in groups if host.host_name in groups[name]]
        self.hostgroups = Hostgroups([Hostgroup({'hostgroup_name': name, 'members': members})
                                      for (name, members) in groups.items()])

    def get_factories(self):
        return (ComplexExpressionFactory('hostgroups', self.hostgroups, self.hosts),
                ComplexExpressionFactory('templates', self.hosts, self.hosts))

    def test_expressions(self):
        for factory in self.get_factories():
            for (expr, expected) in EXPRESSIONS.items():
                node = factory.eval_cor_pattern(expr)
                self.assertTrue(node.is_valid(), (expr, node.configuration_errors))
                self.assertEqual(expected.split(), sorted(node.resolve_elements()),
                                 (factory.ctx, expr))

    def test_bad_expressions(self):
        for factory in self.get_factories():
            for (expr, error) in BAD_EXPRESSIONS.items():
                node = factory.eval_cor_pattern(expr)
                self.assertFalse(node.is_valid(), expr)
                self.assertEqual(1, len(node.configuration_errors), expr)
                self.assertIn(expr, node.configuration_errors[0])
                self.assertIn(error, node.configuration_errors[0])

    def test_unknown_groups(self):
        (hostgroups, templates) = self.get_factories()
        for expr in UNKNOWN_GROUPS:
            node = hostgroups.eval_cor_pattern(expr)
            self.assertFalse(node.is_valid(), expr)
            self.assertEqual(["the hostgroup 'nope' is unknown"], node.configuration_errors)
            # We do not know the templates that no host uses
            self.assertTrue(templates.eval_cor_pattern(expr).is_valid())

    # In a service template, "host_name !l1" removes l1 from the hostgroup_name
    def test_removed_host_in_a_template(self):
        node = self.get_factories()[1].eval_cor_pattern('!l1')
        self.assertTrue(node.is_valid())
        self.assertEqual(set(), node.resolve_elements())


class TestComplexHostgroupsErrors(ShinkenTest):

    # The configuration is in the test
    def setUp(self):
        pass

    def load_with(self, objects):
        with io.open(os.path.join(HERE, 'etc/shinken_complex_hostgroups.cfg')) as f:
            conf = f.read().replace('cfg_file=', 'cfg_file=%s/etc/' % HERE)
            conf = conf.replace('resource_file=', 'resource_file=%s/etc/' % HERE)
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, 'more.cfg')
            with io.open(path, 'w') as f:
                f.write(objects)
            conf += u'\ncfg_file=%s\n' % path
            path = os.path.join(tmp_dir, 'shinken.cfg')
            with io.open(path, 'w') as f:
                f.write(conf)
            self.setup_with_file(path)
        for b in self.broks:
            b.prepare()
        return ''.join(b.data['log'] for b in self.broks if b.type == 'log')

    def test_errors_are_reported(self):
        for (prop, expr, error) in (
                ('hostgroup_name', 'linux&nope', "the hostgroup 'nope' is unknown"),
                ('hostgroup_name', '(linux,web', "a '(' without ')'"),
                ('hostgroup_name', '!linux', 'only hosts to remove'),
                ('register 0\n  host_name', '(http,linux', "a '(' without ')'"),
                ('register 0\n  host_name', '!generic-host', 'only hosts to remove')):
            logs = self.load_with(
                u'define service {\n  use generic-service\n  service_description the-bad-one\n'
                u'  check_command check_service\n  %s %s\n}\n' % (prop, expr))
            self.assertFalse(self.conf.conf_is_correct, expr)
            # A set, as each load gives one more handler to the logger
            lines = set(line for line in logs.splitlines() if error in line)
            self.assertEqual(1, len(lines), (expr, lines))
            # The name and the file are in the same line for a template, else in the last one
            self.assertRegex(logs, r"(In the-bad-one is incorrect|service template 'the-bad-one').*"
                                   r'more\.cfg:1')


if __name__ == '__main__':
    unittest.main()
