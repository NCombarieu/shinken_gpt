#!/usr/bin/env python

# "shinken-arbiter -v" as the administrator runs it: it must end with the list of
# the errors, never with a traceback.

import os
import socket
import subprocess
import sys

from conf_from_text import ConfFromText, unittest
from http_test_server import unused_local_port

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HOST = "define host{\n use gen-host\n host_name h1\n %s\n}\n"
SERVICE = "define service{\n use gen-service\n host_name %s\n service_description %s\n %s\n}\n"


class TestArbiterVerify(ConfFromText):

    def verify(self, objects, params=''):
        """Run the check of the arbiter, and return its exit code and its output."""
        path = self.write_conf(objects, params + "local_log=/dev/null\n")
        res = subprocess.run(
            [sys.executable, os.path.join(ROOT, 'bin', 'shinken-arbiter'), '-v', '-c', path],
            capture_output=True, text=True, timeout=50, check=False)
        output = res.stdout + res.stderr
        self.assertNotIn('Traceback', output)
        return res.returncode, output

    def verify_objects(self, objects):
        return self.verify(objects, "modules_dir=%s\n" % os.path.join(ROOT, 'modules'))

    def assert_verify_refuses(self, objects, *messages):
        code, output = self.verify_objects(objects)
        self.assertEqual(1, code, output)
        self.assertIn('Configuration is incorrect, sorry, I bail out', output)
        for message in messages:
            self.assertIn(message, output)

    def test_correct_configuration(self):
        code, output = self.verify_objects(HOST % '')
        self.assertEqual(0, code, output)
        self.assertIn('Things look okay', output)

    def test_directive_that_changes_nothing(self):
        code, output = self.verify_objects(HOST % 'retain_status_information 0')
        self.assertEqual(0, code, output)
        self.assertIn('The directive retain_status_information is not managed', output)

    def test_missing_modules_dir(self):
        for path in ('/nonexistent/modules', __file__):
            code, output = self.verify(HOST % '', 'modules_dir=%s\n' % path)
            self.assertEqual(2, code, output)
            self.assertIn("The modules directory '%s' (modules_dir) does not exist" % path,
                          output)

    def test_missing_modules_dir_of_another_daemon(self):
        ini = os.path.join(os.path.dirname(self.write_conf('')), 'daemon.ini')
        for name in ('scheduler', 'poller', 'reactionner', 'broker', 'receiver'):
            with self.subTest(name=name):
                with open(ini, 'w', encoding='utf-8') as fd:
                    fd.write('[daemon]\nworkdir=%s\npidfile=%%(workdir)s/%s.pid\n'
                             'use_local_log=0\nhost=127.0.0.1\nport=%d\n'
                             'modules_dir=/nonexistent/modules\n'
                             % (self.conf_dir, name, unused_local_port()))
                res = subprocess.run(
                    [sys.executable, os.path.join(ROOT, 'bin', 'shinken-' + name), '-c', ini],
                    capture_output=True, text=True, timeout=50, check=False)
                output = res.stdout + res.stderr
                self.assertNotIn('Traceback', output)
                self.assertEqual(2, res.returncode, output)
                self.assertIn("The modules directory '/nonexistent/modules' (modules_dir)",
                              output)

    def test_dependency_on_a_service_with_an_unknown_host(self):
        self.assert_verify_refuses(
            HOST % '' + SERVICE % ('nope', 'father', '') +
            SERVICE % ('h1', 'son', 'service_dependencies nope,father'),
            "The service 'father' got an unknown host_name 'nope'")

    def test_business_rule_on_a_service_with_an_unknown_host(self):
        for rule in (SERVICE % ('h1', 'rule', 'check_command bp_rule!nope,s'),
                     "define host{\n use gen-host\n host_name rule\n"
                     " check_command bp_rule!nope,s\n}\n"):
            with self.subTest(rule=rule):
                self.assert_verify_refuses(HOST % '' + SERVICE % ('nope', 's', '') + rule,
                                           "The service 's' got an unknown host_name 'nope'")

    def test_the_errors_of_the_realms_are_shown_too(self):
        self.assert_verify_refuses(
            "define realm{\n realm_name A\n default 1\n}\n"
            "define realm{\n realm_name B\n}\n" +
            HOST % 'realm B' + SERVICE % ('nope', 'father', '') +
            SERVICE % ('h1', 'son', 'service_dependencies nope,father'),
            "The service 'father' got an unknown host_name 'nope'",
            "The realm B has hosts but no scheduler!")

    def test_module_without_type(self):
        module = "define module{\n module_name %s\n %s\n}\n"
        good = module % ('good', 'module_type named_pipe')
        bad = module % ('bad', 'modul_type named_pipe')
        parent = module % ('parent', 'module_type livestatus\n modules bad')
        daemon = ("define %s{\n %s_name mine\n address localhost\n spare 0\n port 7777\n"
                  " modules good,%s\n %s\n}\n")
        for my_type in ('arbiter', 'scheduler', 'poller', 'reactionner', 'broker', 'receiver'):
            host_name = 'host_name %s' % socket.gethostname() if my_type == 'arbiter' else ''
            for used in ('bad', 'parent'):
                with self.subTest(my_type=my_type, used=used):
                    self.assert_verify_refuses(
                        HOST % '' + good + bad + parent +
                        daemon % (my_type, my_type, used, host_name),
                        "the module 'bad' in ", "test.cfg:10 has no module_type")
        code, output = self.verify_objects(HOST % '' + good + bad +
                                           daemon % ('broker', 'broker', '', ''))
        self.assertEqual(0, code, output)
        self.assertIn("test.cfg:10 has no module_type. No daemon uses it", output)

    def test_modules_created_from_the_parameters_of_nagios(self):
        modules_dir = 'modules_dir=%s\n' % os.path.join(ROOT, 'modules')
        for line in ('command_file=/tmp/x', 'log_file=/tmp/x', 'state_retention_file=/tmp/x',
                     'host_perfdata_file=/tmp/x', 'service_perfdata_file=/tmp/x', 'use_syslog=1'):
            with self.subTest(line=line):
                code, output = self.verify(HOST % '', modules_dir + line + '\n')
                self.assertEqual(0, code, output)
                self.assertIn('autogenerated', output)


if __name__ == '__main__':
    unittest.main()
