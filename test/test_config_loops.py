#!/usr/bin/env python

# A definition that uses itself, directly or not, must be a configuration
# error. Since Python 3.11 an endless recursion no longer stops on the C stack:
# it takes all the memory of the machine, so the arbiter is run with a limit.

import os
import subprocess
import sys

from conf_from_text import ConfFromText, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PERIOD = """
define timeperiod{
    timeperiod_name %s
    monday          00:00-24:00
    exclude         %s
}
"""

REALM = """
define realm{
    realm_name      %s
    realm_members   %s
}
"""

# A scheduler and a broker, so the only errors are the loops
SATELLITES = """
define scheduler{
    scheduler_name  s1
    realm           %s
}
define broker{
    broker_name     b1
    realm           %s
}
"""


def templates(kind, *links):
    return ''.join("define %s{\n name %s\n use %s\n register 0\n}\n" % (kind, name, use)
                   for name, use in links)


class TestConfigLoops(ConfFromText):

    def test_host_templates(self):
        # tpl-user is not in the loop but goes in it
        self.load(templates('host', ('tpl-user', 'tpl-a'), ('tpl-a', 'tpl-b'), ('tpl-b', 'tpl-a')) +
                  "define host{\n host_name h1\n use tpl-user\n}\n")
        self.assert_refused("There is a loop in the templates used by the host template 'tpl-a'",
                            'test.cfg:6')

    def test_many_ways_in_the_loop(self):
        """With several templates in each one, the depth limit alone is not enough."""
        names = ['tpl-%d' % i for i in range(5)]
        self.load(templates('host', *((name, ','.join(n for n in names if n != name))
                                      for name in names)) +
                  "define host{\n host_name h1\n use tpl-0\n}\n")
        self.assert_refused('There is a loop in the templates')

    def test_service_templates(self):
        self.load(templates('service', ('tpl-a', 'tpl-b'), ('tpl-b', 'tpl-a')) +
                  "define host{\n host_name h1\n use gen-host\n}\n"
                  "define service{\n host_name h1\n service_description s\n use tpl-a\n}\n")
        self.assert_refused("There is a loop in the templates used by the service template 'tpl-a'",
                            'test.cfg:1')

    def test_shared_grand_parent_is_not_a_loop(self):
        self.load(templates('host', ('tpl-a', 'tpl-c'), ('tpl-b', 'tpl-c'), ('tpl-c', 'gen-host')) +
                  "define host{\n host_name h1\n use tpl-a,tpl-b\n}\n")
        self.assert_correct()
        self.assertEqual({'tpl-a', 'tpl-b', 'tpl-c', 'gen-host'},
                         set(self.conf.hosts.find_by_name('h1').tags))

    def test_realms(self):
        self.load(REALM % ('A', 'B') + REALM % ('B', 'A') + SATELLITES % ('A', 'A'))
        self.assert_refused("There is a loop in the realm_members of the realm 'A'", 'test.cfg:2')

    def test_shared_sub_realm_is_not_a_loop(self):
        self.load(REALM % ('A', 'B,C') + REALM % ('B', 'D') + REALM % ('C', 'D') +
                  "define realm{\n realm_name D\n default 1\n}\n" + SATELLITES % ('D', 'A') +
                  "define host{\n host_name h1\n use gen-host\n}\n")
        self.assert_correct()
        self.assertEqual({'A', 'B', 'C'},
                         set(self.names(self.conf.realms.find_by_name('D').higher_realms)))

    def test_timeperiod_exclude(self):
        self.load(PERIOD % ('a', 'b') + PERIOD % ('b', 'a'))
        self.assert_refused('is in a loop in exclude parameter')

    def test_shared_exclude_is_not_a_loop(self):
        self.load(PERIOD % ('a', 'b,c') + PERIOD % ('b', 'd') + PERIOD % ('c', 'd') +
                  "define timeperiod{\n timeperiod_name d\n tuesday 00:00-24:00\n}\n")
        self.assert_correct()

    def test_arbiter_ends_with_an_error(self):
        for objects, message in (
                (templates('host', ('tpl-a', 'tpl-b'), ('tpl-b', 'tpl-a')) +
                 "define host{\n host_name h1\n use tpl-a\n}\n",
                 "loop in the templates used by the host template 'tpl-a'"),
                (REALM % ('A', 'B') + REALM % ('B', 'A'), "loop in the realm_members"),
                (PERIOD % ('a', 'b') + PERIOD % ('b', 'a'), "is in a loop in exclude")):
            path = self.write_conf(objects, "local_log=/dev/null\nmodules_dir=%s\n"
                                   % os.path.join(ROOT, 'modules'))
            limited = ("import resource, runpy, sys\n"
                       "resource.setrlimit(resource.RLIMIT_AS, (2 ** 31, 2 ** 31))\n"
                       "sys.argv = sys.argv[1:]\n"
                       "runpy.run_path(sys.argv[0], run_name='__main__')\n")
            res = subprocess.run(
                [sys.executable, '-c', limited, os.path.join(ROOT, 'bin', 'shinken-arbiter'),
                 '-v', '-c', path],
                capture_output=True, text=True, timeout=50, check=False)
            self.assertEqual(1, res.returncode, res.stdout[-2000:] + res.stderr[-2000:])
            self.assertIn(message, res.stdout)
            self.assertNotIn('Traceback', res.stdout + res.stderr)


class TestRecursionLimit(unittest.TestCase):

    def test_limit_is_bounded(self):
        for daemon in ('arbiter', 'scheduler'):
            code = ("import runpy, sys\n"
                    "runpy.run_path(%r)\n"
                    "print(sys.getrecursionlimit())\n"
                    % os.path.join(ROOT, 'bin', 'shinken-%s' % daemon))
            res = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                                 timeout=50, check=True)
            self.assertLessEqual(int(res.stdout.split()[-1]), 100000)


if __name__ == '__main__':
    unittest.main()
