#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Runs of bin/shinken-discovery, with runners that only write their data."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A runner writes the content of its file. Its arguments are kept, to know what it got
RUNNER = '''
import json, sys
with open(sys.argv[1] + '.args', 'a') as handle:
    handle.write(json.dumps(sys.argv[2:]) + chr(10))
sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())
'''

SCAN = '''Launching the scan
srv-1.example.com::isup=1
srv-1.example.com::ip=192.0.2.1
srv-1.example.com::openports=22,80
srv-1.example.com::os=linux
192.0.2.9::isup=1
192.0.2.9::ip=192.0.2.9
'''


def rule(name, creation_type='host', **props):
    """A discoveryrule. In props: plus_use for +use, minus_use for -use."""
    lines = ['discoveryrule_name ' + name, 'creation_type ' + creation_type]
    for key, value in props.items():
        key = key.replace('plus_', '+').replace('minus_', '-').replace('order', 'discoveryrule_order')
        lines.append('%s %s' % (key, value))
    return 'define discoveryrule {\n    %s\n}\n' % '\n    '.join(lines)


class DiscoveryTest(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='shinken-discovery-')
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.output = self.path('out')
        os.mkdir(self.output)
        self.write('runner.py', RUNNER)

    def path(self, *names):
        return os.path.join(self.dir, *names)

    def write(self, name, content):
        with open(self.path(name), 'w', encoding='utf-8', newline='') as handle:
            handle.write(content)

    def runner(self, name, data, args='', **matches):
        """The definition of a runner that writes data."""
        self.write(name, data)
        lines = ['%s %s' % (key, value) for key, value in matches.items()]
        return ('define command {\n    command_name %s\n    command_line %s %s %s %s\n}\n'
                'define discoveryrun {\n    discoveryrun_name %s\n    discoveryrun_command %s\n'
                '    %s\n}\n' % (name, sys.executable, self.path('runner.py'), self.path(name), args,
                                 name, name, '\n    '.join(lines)))

    def launches(self, name):
        """The arguments of each launch of a runner."""
        try:
            with open(self.path(name + '.args')) as handle:
                return [json.loads(line) for line in handle]
        except FileNotFoundError:
            return []

    def discover(self, config, *options, code=0):
        """Run shinken-discovery, and return what it wrote: {file: content}."""
        self.write('discovery.cfg', config)
        result = subprocess.run(
            [sys.executable, os.path.join(REPO, 'bin', 'shinken-discovery'),
             '-c', self.path('discovery.cfg'), '-o', self.output] + list(options),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=50,
            cwd=self.dir, env=dict(os.environ, PYTHONPATH=REPO))
        self.assertEqual(code, result.returncode, result.stdout)
        self.assertNotIn('Traceback', result.stdout)
        self.log = result.stdout
        files = {}
        for root, _dirs, names in os.walk(self.output):
            for name in names:
                path = os.path.join(root, name)
                with open(path, encoding='utf-8', newline='') as handle:
                    files[os.path.relpath(path, self.output)] = handle.read()
        return files

    def properties(self, content):
        """The properties of the only object of a file."""
        first, *lines, last, end = content.split('\n')
        self.assertRegex(first, r'^define \w+ \{$')
        self.assertEqual(('}', ''), (last, end))
        return {key: value.strip() for key, _, value in
                (line.strip().partition(' ') for line in lines)}


class TestRules(DiscoveryTest):

    def test_files(self):
        """One directory for each host, with a file for the host and one for each service."""
        files = self.discover(
            self.runner('scan', SCAN) +
            rule('generic', isup='1', plus_use='generic-host') +
            rule('http', 'service', openports='^80$', service_description='Http',
                 check_command='check_http') +
            rule('ftp', 'service', openports='^21$', service_description='Ftp',
                 check_command='check_ftp'))
        self.assertEqual({'srv-1/srv-1.cfg', 'srv-1/Http.cfg', '192.0.2.9/192.0.2.9.cfg'},
                         set(files))
        self.assertEqual({'host_name': '192.0.2.9', 'address': '192.0.2.9', 'use': 'generic-host'},
                         self.properties(files['192.0.2.9/192.0.2.9.cfg']))
        service = self.properties(files['srv-1/Http.cfg'])
        self.assertEqual(('srv-1', 'Http', 'check_http'),
                         tuple(service[key] for key in ('host_name', 'service_description',
                                                        'check_command')))
        self.assertTrue(files['srv-1/Http.cfg'].startswith('define service {\n'))

    def test_order(self):
        """The templates are in the order of discoveryrule_order, a number."""
        files = self.discover(
            self.runner('scan', SCAN) +
            rule('last', isup='1', order='1000', plus_use='last') +
            rule('generic', isup='1', order='999', plus_use='generic-host') +
            rule('ssh', openports='^22$', order='2', plus_use='ssh') +
            rule('linux', os='linux', plus_use='linux') +
            rule('bad', isup='1', order='x', plus_use='bad') +
            rule('http', openports='^80$', order='10', plus_use='http'))
        self.assertEqual('linux,bad,ssh,http,generic-host,last',
                         self.properties(files['srv-1/srv-1.cfg'])['use'])
        self.assertEqual('bad,generic-host,last',
                         self.properties(files['192.0.2.9/192.0.2.9.cfg'])['use'])
        self.assertIn('rule bad: bad value for discoveryrule_order', self.log)

    def test_add_replace_and_remove(self):
        files = self.discover(
            self.runner('scan', SCAN) +
            rule('first', os='linux', order=1, use='base, linux', contact_groups='admins',
                 plus__TAGS='a', _PORT='80,80', check_command='check_tcp!80,80') +
            rule('second', os='linux', order=2, plus_use='http,linux', plus__TAGS='b, a',
                 minus_use='base', contact_groups='users') +
            # A rule that only removes something
            rule('third', os='linux', order=3, minus_use='linux', minus_contact_groups='users',
                 minus_hostgroups='unknown'))
        self.assertEqual({'host_name': 'srv-1', 'address': '192.0.2.1', 'use': 'http',
                          '_TAGS': 'a,b', '_PORT': '80,80', 'check_command': 'check_tcp!80,80'},
                         self.properties(files['srv-1/srv-1.cfg']))

    def test_service_rules(self):
        """They do not change the host, and several rules can make one service."""
        files = self.discover(
            self.runner('scan', SCAN) +
            rule('host', isup='1', use='generic-host', check_command='check_host_alive') +
            rule('http', 'service', openports='^80$', order=1, service_description='Http',
                 check_command='check_http', use='generic-service') +
            rule('linux', 'service', os='linux', order=2, service_description='Http',
                 plus_use='linux-service', check_command='check_http_linux'))
        self.assertEqual({'host_name': 'srv-1', 'address': '192.0.2.1', 'use': 'generic-host',
                          'check_command': 'check_host_alive'},
                         self.properties(files['srv-1/srv-1.cfg']))
        self.assertEqual({'host_name': 'srv-1', 'service_description': 'Http',
                          'use': 'generic-service,linux-service',
                          'check_command': 'check_http_linux'},
                         self.properties(files['srv-1/Http.cfg']))


class TestSecondLevel(DiscoveryTest):
    """A runner with a filter is launched for each host that it matches."""

    RULES = (rule('snmp', snmp='1', plus_use='snmp') + rule('up', isup='1', plus_use='generic-host'))

    def test_second_level(self):
        files = self.discover(
            self.runner('scan', SCAN) +
            self.runner('snmp', 'srv-1::snmp=1\nsrv-1::_COMMUNITY=public\n',
                        args='$HOSTNAME$ $_HOSTIP$ $_HOSTOPENPORTS$', openports='^22$') +
            self.runner('windows', '', os='windows') + self.RULES)
        self.assertEqual([[]], self.launches('scan'))
        # Not at the same time as the scan, without the data of a host
        self.assertEqual([['srv-1', '192.0.2.1', '22,80']], self.launches('snmp'))
        self.assertEqual([], self.launches('windows'))
        self.assertEqual({'host_name': 'srv-1', 'address': '192.0.2.1', '_COMMUNITY': 'public',
                          'use': 'generic-host,snmp'},
                         self.properties(files['srv-1/srv-1.cfg']))

    def test_whole_names(self):
        files = self.discover(
            'strip_idname_fqdn=0\n' + self.runner('scan', SCAN) +
            self.runner('snmp', 'srv-1.example.com::snmp=1\n', args='$HOSTNAME$', os='linux') +
            self.RULES)
        self.assertEqual([['srv-1.example.com']], self.launches('snmp'))
        host = self.properties(files['srv-1.example.com/srv-1.example.com.cfg'])
        self.assertEqual('generic-host,snmp', host['use'])

    def test_timeout(self):
        files = self.discover(
            'runners_timeout=1\n' + self.runner('scan', SCAN) +
            'define command {\n command_name slow\n command_line /bin/sleep 100\n}\n'
            'define discoveryrun {\n discoveryrun_name slow\n discoveryrun_command slow\n'
            ' os linux\n}\n' + self.RULES)
        self.assertIn('srv-1/srv-1.cfg', files)

    def test_chosen_runners(self):
        self.discover(self.runner('scan', SCAN) + self.runner('other', '') + self.RULES,
                      '-r', 'scan')
        self.assertEqual([], self.launches('other'))
        self.assertEqual([[]], self.launches('scan'))


if __name__ == '__main__':
    unittest.main()
