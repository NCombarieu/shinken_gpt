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
from unittest import mock

from shinken.objects.config import Config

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

    config_name = 'discovery.cfg'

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

    def discover(self, config, *options, code=0, python_path=''):
        """Run shinken-discovery, and return what it wrote: {file: content}."""
        self.write(self.config_name, config)
        result = subprocess.run(
            [sys.executable, os.path.join(REPO, 'bin', 'shinken-discovery'),
             '-c', self.path(self.config_name), '-o', self.output] + list(options),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=50,
            cwd=self.dir, env=dict(os.environ, PYTHONPATH=os.pathsep.join([REPO, python_path])))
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


class TestOutput(DiscoveryTest):

    def test_existing_files(self):
        config = (self.runner('scan', SCAN) + rule('up', isup='1', use='generic-host') +
                  rule('ssh', 'service', openports='^22$', service_description='Ssh /22',
                       check_command='check_ssh'))
        first = self.discover(config)
        self.assertIn('srv-1/Ssh _22.cfg', first)
        path = os.path.join(self.output, 'srv-1', 'srv-1.cfg')
        with open(path, 'w') as handle:
            handle.write('mine')
        self.assertEqual('mine', self.discover(config)['srv-1/srv-1.cfg'])
        self.assertIn('already exists', self.log)
        self.assertEqual(first, self.discover(config, '-w'))

    def test_directory_that_can_not_be_created(self):
        with open(os.path.join(self.output, 'srv-1'), 'w'):
            pass  # a file has the name of the directory
        files = self.discover(self.runner('scan', SCAN + 'srv-3::isup=1\n') +
                              rule('up', isup='1', use='generic-host'))
        self.assertIn('srv-3/srv-3.cfg', files)
        self.assertIn('Cannot create the file', self.log)

    def test_no_output_directory(self):
        os.rmdir(self.output)
        self.discover(self.runner('scan', SCAN), code=2)
        self.assertIn('%s does not exist' % self.output, self.log)
        self.assertEqual([], self.launches('scan'))

    def test_merge(self):
        """Two addresses of one device: the name that it gives wins."""
        scan = ''.join('192.0.2.%d::isup=1\n192.0.2.%d::ip=192.0.2.%d\n' % (i, i, i)
                       for i in (1, 2, 3))
        names = {'1': 'switch', '2': 'switch', '3': 'router'}
        config = self.runner('scan', scan) + rule('up', isup='1', use='generic-host')
        config += rule('snmp', 'service', sysname='.', service_description='Snmp',
                       check_command='check_snmp')
        for number, name in names.items():
            config += self.runner(
                'name' + number, '%(name)s::sysname=%(name)s\n%(name)s::_PORT=%(nb)s\n'
                '%(name)s::_SLOT=%(nb)s0\n%(name)s::_ONLY%(nb)s=x\n%(name)s::_SAME=y\n' %
                {'name': name, 'nb': number}, ip='^192.0.2.%s$' % number)
        files = self.discover(config, '--merge')
        self.assertEqual({'switch/switch.cfg', 'switch/Snmp.cfg', 'router/router.cfg',
                          'router/Snmp.cfg'}, set(files))
        self.assertEqual({'host_name': 'switch', 'address': '192.0.2.1', 'use': 'generic-host',
                          '_PORT': '1,2', '_SLOT': '10,20', '_ONLY1': 'x', '_ONLY2': 'x',
                          '_SAME': 'y'}, self.properties(files['switch/switch.cfg']))
        self.assertEqual({'host_name': 'switch', 'service_description': 'Snmp',
                          'check_command': 'check_snmp'},
                         self.properties(files['switch/Snmp.cfg']))


BACKEND = '''
from shinken.basemodule import BaseModule
properties = {"daemons": ["discovery"], "type": "fake_backend", "external": False}

def get_instance(conf):
    return Backend(conf)

class Backend(BaseModule):
    def write_host_config_to_db(self, host, props):
        with open(self.myconf.path, "a") as handle:
            handle.write("%s %s;" % (host, sorted(props.items())))
'''

# The calls that we do, as in the documentation of pymongo 3.7 to 4
PYMONGO = '''
import json

class MongoClient(dict):
    def __init__(self, uri):
        self.uri = uri
    def server_info(self):
        if "bad" in self.uri:
            raise ValueError("no server")
    def __getitem__(self, name):
        return Database(self.uri)

class Database:
    def __init__(self, path):
        self.hosts = Collection(path + "/hosts")
        self.discovered_hosts = Collection(path + "/discovered_hosts")
    def __bool__(self):
        raise NotImplementedError("Database objects do not implement truth value testing")

class Collection:
    def __init__(self, path):
        self.path = path
        try:
            with open(path) as handle:
                self.docs = json.load(handle)
        except FileNotFoundError:
            self.docs = {}
    def count_documents(self, query):
        (key, value), = query.items()
        return len([doc for doc in self.docs.values() if doc[key] == value])
    def replace_one(self, query, doc, upsert=False):
        assert upsert and query == {"_id": doc["_id"]}
        self.docs[doc["_id"]] = dict(doc)
        with open(self.path, "w") as handle:
            json.dump(self.docs, handle)
'''


class TestModules(DiscoveryTest):

    def setUp(self):
        super().setUp()
        self.config = self.runner('scan', SCAN) + rule('up', isup='1', use='generic-host')
        # The module of the option is not the last one
        for name, module_type, params in (
                ('store', 'fake_backend', 'path ' + self.path('store')),
                ('mongo', 'mongodb', 'uri %s\n    database db' % self.dir),
                ('down', 'mongodb', 'uri bad\n    database db'),
                ('other', 'other', '')):
            self.config += ('define module {\n    module_name %s\n    module_type %s\n    %s\n}\n'
                            % (name, module_type, params))

    def test_backend(self):
        os.makedirs(self.path('modules', 'fake_backend'))
        self.write('modules/fake_backend/module.py', BACKEND)
        expected = ("srv-1 [('address', '192.0.2.1'), ('host_name', 'srv-1'), "
                    "('use', 'generic-host')];192.0.2.9 [('address', '192.0.2.9'), "
                    "('host_name', '192.0.2.9'), ('use', 'generic-host')];")
        self.discover(self.config, '--backend', 'store', '--modules_path', self.path('modules'))
        with open(self.path('store')) as handle:
            self.assertEqual(expected, handle.read())
        # By default, the modules of the daemons
        self.discover('modules_dir=%s\n' % self.path('modules') + self.config,
                      '--backend', 'store')
        with open(self.path('store')) as handle:
            self.assertEqual(expected * 2, handle.read())

    def test_bad_options(self):
        """The command stops before the scan."""
        os.mkdir(self.path('modules'))
        self.write('modules/pymongo.py', 'raise ImportError("not installed")')
        for option, message in (('--backend=unknown', 'cannot find the module unknown'),
                                ('--backend=store', 'cannot load the module store'),
                                ('--db=unknown', 'cannot find the module unknown'),
                                ('--db=mongo', 'please install the pymongo library')):
            self.discover('modules_dir=%s\n' % self.path('modules') + self.config, option, code=2,
                          python_path=self.path('modules'))
            self.assertIn(message, self.log)
        self.write('modules/pymongo.py', PYMONGO)
        self.discover(self.config, '--db=down', code=2, python_path=self.path('modules'))
        self.assertIn('no server', self.log)
        self.assertEqual([], self.launches('scan'))

    def test_database(self):
        os.mkdir(self.path('lib'))
        self.write('lib/pymongo.py', PYMONGO)
        self.discover(self.config, '--db', 'mongo', python_path=self.path('lib'))
        with open(self.path('discovered_hosts')) as handle:
            hosts = json.load(handle)
        self.assertEqual({'srv-1', '192.0.2.9'}, set(hosts))
        self.assertEqual({'_id': 'srv-1', 'host_name': 'srv-1', 'address': '192.0.2.1',
                          'use': 'generic-host', '_discovery_state': 'discovered'}, hosts['srv-1'])
        self.discover(self.config, '--db', 'mongo', python_path=self.path('lib'))
        self.assertIn("The host 'srv-1' already exists in the database", self.log)


class TestParents(DiscoveryTest):

    SCAN = '''gw.example.com::isup=1
gw.example.com::role=router
gw.example.com::parents=gw.example.com
192.0.2.1::isup=1
192.0.2.1::role=router
srv.example.com::isup=1
srv.example.com::parents=gw.example.com, 192.0.2.1, unknown.example.com, gw
'''

    def parents(self, *rules, options=()):
        config = self.runner('scan', self.SCAN) + rule('up', isup='1', use='generic-host')
        files = self.discover(config + ''.join(rules), *options)
        return {name.split('/')[0]: self.properties(content).get('parents')
                for name, content in files.items()}

    def test_parents(self):
        """Only the hosts that are written: the arbiter refuses an unknown parent."""
        self.assertEqual({'gw': None, '192.0.2.1': None, 'srv': 'gw,192.0.2.1'}, self.parents())

    def test_rules_have_the_last_word(self):
        self.assertEqual({'gw': 'core', '192.0.2.1': 'core', 'srv': 'gw,core'}, self.parents(
            rule('core', isup='1', plus_parents='core', minus_parents='192.0.2.1')))
        self.assertEqual({'gw': 'core', '192.0.2.1': 'core', 'srv': 'core'}, self.parents(
            rule('core', isup='1', parents='core'), options=['-w']))

    def test_merge(self):
        """The parents take the names that the hosts have at the end."""
        self.assertEqual({'router': None, 'srv': 'router'}, self.parents(
            self.runner('name', 'router::sysname=router', role='router'), options=['--merge']))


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


class TestHostileData(DiscoveryTest):
    """Anybody can choose a name in the DNS, or the text of a banner."""

    def runners(self, scan):
        """A scan, and a second level runner with the discovered values in its command."""
        return (self.runner('scan', scan) +
                self.runner('next', '', args='$HOSTNAME$ $_HOSTBANNER$', banner='.') +
                rule('up', banner='.', use='generic-host'))

    def test_command_of_the_next_runner(self):
        canary = self.path('canary')
        self.discover('$USER1$=s3cr3t\n' + self.runners(
            'a::banner=x;touch %(c)s\n'
            'b::banner=`touch %(c)s`$(touch %(c)s)\n'
            'c|touch %(c)s::banner=x\n'
            'd::banner=x&touch %(c)s\n'
            'e::banner=$USER1$\n'
            'f::banner=x>%(c)s\n'
            'g::banner=x\rtouch %(c)s\n'
            "h::banner=x' \\\n" % {'c': canary}))
        self.assertFalse(os.path.exists(canary))
        launches = self.launches('next')
        # The shell refuses the parentheses of b, that the command does not quote
        self.assertEqual(7, len(launches), launches)
        self.assertNotIn('s3cr3t', str(launches))
        self.assertIn(['a', 'xtouch', canary], launches)
        self.assertIn(['e', 'USER1'], launches)
        self.assertIn(['h', 'x'], launches)

    def test_names(self):
        """No file outside of the output directory, and no option for the next runner."""
        for strip in ('0', '1'):
            files = self.discover(
                'strip_idname_fqdn=%s\n' % strip + self.runners(
                    '../../evil::banner=1\n'
                    '..::banner=2\n'
                    '/::banner=3\n'
                    '%s/abs::banner=4\n'
                    '::banner=5\n'
                    '--option::banner=6\n'
                    'rack/1::banner=7\n'
                    'Web (prod)::banner=8\n'
                    '\u00e9t\u00e9::banner=9\n' % self.path('out2')), '-w')
            self.assertLessEqual({'option/option.cfg', 'rack_1/rack_1.cfg', 'Web prod/Web prod.cfg',
                                  '\u00e9t\u00e9/\u00e9t\u00e9.cfg'}, set(files))
            self.assertEqual('rack/1', self.properties(files['rack_1/rack_1.cfg'])['host_name'])
            self.assertEqual({'out', 'runner.py', 'discovery.cfg', 'scan', 'next', 'next.args',
                              'scan.args'}, set(os.listdir(self.dir)))
            self.assertIn("Bad host name, I ignore the line '..::banner=2'", self.log)
        for args in self.launches('next'):
            self.assertFalse(args[0].startswith('-'), args)

    def test_configuration_files(self):
        """A value can not add a property, nor an object, nor use a macro."""
        files = self.discover(self.runners(
            'srv::banner=x\n'
            'srv::ip=192.0.2.1\r  check_command  evil!1\n'
            'srv::_A=1\r}\rdefine command {\r command_name evil\r}\n'
            'srv::_B=$USER1$ {x} ;y\n'
            'srv::_C=continued \\\n'
            'srv::_D=1\u2028}\u0085\x0bx\n'
            'srv::_E check_command=x\n'
            'srv::_F}=x\n'
            'srv::_shares=data,home users\n'))
        content = files['srv/srv.cfg']
        self.assertNotRegex(content, r'[\r;$\\]|\n[ ]*check_command')
        self.assertEqual({'host_name': 'srv', 'address': '192.0.2.1   check_command  evil!1',
                          'use': 'generic-host', '_A': '1  define command   command_name evil',
                          '_B': 'USER1 x y', '_C': 'continued', '_D': '1   x',
                          '_shares': 'data,home users'}, self.properties(content))

    def test_no_illegal_macro_output_chars(self):
        """Void: the administrator wants the raw values, in the commands only."""
        files = self.discover('illegal_macro_output_chars=\n' + self.runners(
            "srv::banner='a&b'\nsrv::_A=1\r}\r$USER1$;\\\n"))
        self.assertEqual([['srv', 'a&b']], self.launches('next'))
        self.assertEqual("1  USER1", self.properties(files['srv/srv.cfg'])['_A'])

    def test_filters_have_the_raw_values(self):
        files = self.discover(
            self.runner('scan', 'srv::macvendor=AT&T "x"\n') +
            self.runner('next', '', args='$_HOSTMACVENDOR$', macvendor='^AT&T "x"$') +
            rule('vendor', macvendor='^AT&T "x"$', use='att'))
        self.assertEqual([['ATT', 'x']], self.launches('next'))
        self.assertEqual('att', self.properties(files['srv/srv.cfg'])['use'])


NMAP = """#!%s
import sys
assert sys.argv[1:4] == ['nmap', '192.0.2.0/24', '-sU'], sys.argv
assert sys.argv[-2] == '-oX', sys.argv
with open(sys.argv[-1], 'w') as handle:
    handle.write('<nmaprun><host><status state="up"/><address addr="192.0.2.10" addrtype="ipv4"/>'
                 '<hostnames><hostname name="web1.example.com"/></hostnames><ports>'
                 '<port protocol="tcp" portid="22"><state state="open"/></port></ports></host>'
                 '<host><status state="up"/><address addr="192.0.2.11" addrtype="ipv4"/>'
                 '<trace><hop ttl="1" ipaddr="192.0.2.10" host="web1.example.com"/>'
                 '<hop ttl="2" ipaddr="192.0.2.11"/></trace></host>'
                 '<host><status state="down"/><address addr="192.0.2.12" addrtype="ipv4"/></host>'
                 '</nmaprun>')
""" % sys.executable


class TestShippedConfiguration(DiscoveryTest):

    def test_templates_of_the_rules_exist(self):
        """Otherwise the arbiter refuses the hosts that are found."""
        config = Config()
        config.read_config_silent = 1
        names = {template['name'][0]
                 for objects in config.read_config_buf(config.read_config(
                     [os.path.join(REPO, 'etc', 'shinken.cfg')])).values()
                 for template in objects if 'name' in template}
        self.assertIn('generic-host', names)
        rules = config.read_config_buf(config.read_config(
            [os.path.join(REPO, 'etc', 'discovery', 'discovery_rules.cfg')]))['discoveryrule']
        self.assertNotEqual([], rules)
        for rule in rules:
            used = ','.join(rule.get('use', []) + rule.get('+use', [])).split(',')
            self.assertEqual([], [name for name in used if name and name not in names], rule)

    def test_nmap(self):
        """The configuration of etc/, the real runner and a fake nmap."""
        etc = self.path('etc')
        shutil.copytree(os.path.join(REPO, 'etc'), etc)
        for path, name, value in (
                ('resource.d/paths.cfg', '$PLUGINSDIR$', os.path.join(REPO, 'libexec')),
                ('discovery/discovery.cfg', 'log_file', self.path('log'))):
            with open(os.path.join(etc, path), encoding='utf-8') as handle:
                lines = handle.readlines()
            self.assertEqual(1, len([line for line in lines if line.startswith(name + '=')]))
            self.write(os.path.join(etc, path), ''.join(
                '%s=%s\n' % (name, value) if line.startswith(name + '=') else line
                for line in lines))
        os.mkdir(self.path('bin'))
        self.write('bin/sudo', NMAP)
        os.chmod(self.path('bin', 'sudo'), 0o755)
        with open(os.path.join(etc, 'discovery', 'discovery.cfg'), encoding='utf-8') as handle:
            config = handle.read()
        # In its directory, for the relative paths
        self.config_name = os.path.join(etc, 'discovery', 'discovery.cfg')
        with mock.patch.dict(os.environ, PATH=self.path('bin') + ':' + os.environ['PATH']):
            files = self.discover(config, '-r', 'nmap')
        self.assertEqual({'web1/web1.cfg', '192.0.2.11/192.0.2.11.cfg'}, set(files))
        self.assertEqual({'host_name': 'web1', 'address': '192.0.2.10', 'use': 'generic-host'},
                         self.properties(files['web1/web1.cfg']))
        self.assertEqual('web1', self.properties(files['192.0.2.11/192.0.2.11.cfg'])['parents'])

    def test_modules_of_the_shipped_configuration(self):
        """--db and --backend name a module of etc/modules."""
        config = Config()
        config.read_config_silent = 1
        modules = config.read_config_buf(config.read_config(
            [os.path.join(REPO, 'etc', 'discovery', 'discovery.cfg')]))['module']
        self.assertIn(['livestatus'], [module['module_name'] for module in modules])


if __name__ == '__main__':
    unittest.main()
