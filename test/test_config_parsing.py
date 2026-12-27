#!/usr/bin/env python

# How the configuration files are cut into objects and parameters.

import logging
import os
from unittest import mock

from conf_from_text import ConfFromText, unittest

from shinken.daemon import Daemon
from shinken.property import IntegerProp
from shinken.objects.config import Config


class TestContinuationLines(ConfFromText):

    def command_line(self, value):
        self.load("define command{\n command_name c\n command_line %s\n}\n"
                  "define command{\n command_name after\n command_line after\n}\n" % value)
        self.assert_correct()
        self.assertEqual('after', self.conf.commands.find_by_name('after').command_line)
        return self.conf.commands.find_by_name('c').command_line

    def test_value_ending_with_a_backslash_and_letters(self):
        for end in (r'\s', r'\ss', r'\d', r'\\s', r'C:\data\s'):
            value = '/bin/true -r foo' + end
            self.assertEqual(value, self.command_line(value))

    def test_continuation_line(self):
        for end in ('\\', '\\   ', '\\ ; comment'):
            self.assertEqual('/bin/true -a -b',
                             self.command_line('/bin/true -a %s\n     -b' % end))


class TestFilesOrder(ConfFromText):

    def write_dir(self, files):
        root = os.path.join(os.path.dirname(self.write_conf('')), 'a=b')
        for name, content in files.items():
            path = os.path.join(root, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fd:
                fd.write(content)
        return root

    def read(self, root, params, reverse):
        """Read a configuration with a filesystem that lists the files in one order."""
        def walk(top, followlinks=False, onerror=None):
            entries = sorted(os.listdir(top), reverse=reverse)
            dirs = [entry for entry in entries if os.path.isdir(os.path.join(top, entry))]
            yield top, dirs, [entry for entry in entries if entry not in dirs]
            for entry in dirs:
                yield from walk(os.path.join(top, entry))

        main = os.path.join(self.conf_dir, 'main.cfg')
        with open(main, 'w', encoding='utf-8') as fd:
            fd.write(params % root)
        conf = Config()
        with mock.patch('os.walk', walk):
            raw = conf.read_config_buf(conf.read_config([main]))
            conf.create_objects(raw)
            conf.load_triggers()
            conf.packs.load_file(root)  # the daemons never do it, but a module can
        return conf

    def test_last_definition_does_not_depend_on_the_filesystem(self):
        root = self.write_dir({
            '%s/%s.%s' % (sub, name, kind): content % (sub + name)
            for sub in ('x', 'y') for name in ('1', '2')
            for kind, content in (('cfg', 'define host{\n host_name h\n alias %s\n}\n'),
                                  ('trig', 'x = "%s"\n'),
                                  ('pack', '{"name": "p", "path": "%s"}'))})
        for reverse in (False, True):
            conf = self.read(root, 'cfg_dir=%s\ntriggers_dir=%%s\n' % root, reverse)
            self.assertEqual('y2', conf.hosts.find_by_name('h').alias)
            self.assertEqual('y2/', conf.packs.find_by_name('p').path)
            self.assertEqual('x = "y2"\n', conf.triggers.find_by_name('2').code_src)

    def test_path_with_an_equal_sign(self):
        root = self.write_dir({'hosts.cfg': 'define host{\n host_name h\n}\n'})
        conf = self.read(root, 'cfg_dir=%s\n', False)
        self.assertEqual(os.path.join(root, 'hosts.cfg') + ':1',
                         conf.hosts.find_by_name('h').imported_from)


@unittest.skipIf(os.getuid() == 0, 'needs an ordinary account: root reads all the files')
class TestUnreadDirectory(ConfFromText):
    """os.walk() ignores without a word the directories that it cannot read."""

    def load_with_closed(self, params, closed):
        main = self.write_conf('', params)
        path = os.path.join(self.conf_dir, closed)
        os.makedirs(path)
        for name, content in (('h.cfg', 'define host{\n use gen-host\n host_name h\n}\n'),
                              ('t.trig', 'pass\n')):
            with open(os.path.join(path, name), 'w', encoding='utf-8') as fd:
                fd.write(content)
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o700)
        self.setup_with_file(main)
        return path

    def assert_warned(self, path):
        self.assert_correct()
        line, = [line for line in self.logs().splitlines() if path in line]
        self.assertIn("WARNING: ", line)
        self.assertIn("The directory '%s' is ignored, with what it holds: Permission denied" % path,
                      line)

    def test_below_a_cfg_dir(self):
        # Not an error: this can be the lost+found of a mount point
        self.assert_warned(self.load_with_closed('cfg_dir=objects\n', 'objects/closed'))
        self.assertIsNone(self.conf.hosts.find_by_name('h'))

    def test_below_a_triggers_dir(self):
        self.assert_warned(self.load_with_closed('triggers_dir=triggers\n', 'triggers/closed'))

    def test_the_one_that_the_configuration_names(self):
        for name in ('cfg_dir', 'triggers_dir'):
            with self.subTest(name):
                path = self.load_with_closed('%s=objects\n' % name, 'objects')
                self.assert_refused("Cannot open config dir '%s'" % path, 'Permission denied')

    def test_missing_directory(self):
        self.load('', 'cfg_dir=nowhere\n')
        self.assert_refused("Cannot open config dir '%s/nowhere'" % self.conf_dir, 'No such file')
        self.load('', 'cfg_dir=base.cfg\n')
        self.assert_refused("Cannot open config dir '%s/base.cfg'" % self.conf_dir,
                            'Not a directory')


class TestParameters(ConfFromText):

    def test_bad_values(self):
        """Lines 1 to 3 of shinken.cfg are written by write_conf()."""
        self.load("define host{\n use gen-host\n host_name h\n}\n",
                  "interval_length=abc\nenable_notifications=maybe\n"
                  "check_host_freshness\nlog_rotation_method=\nservice_check_timeout=30\n")
        self.assert_refused('interval_length', "'abc'", 'shinken.cfg:4')
        self.assert_refused('enable_notifications', "'maybe'", 'shinken.cfg:5')
        self.assert_refused('check_host_freshness', 'no = sign', 'shinken.cfg:6')
        self.assert_refused('log_rotation_method', 'no value', 'shinken.cfg:7')
        self.assertEqual(60, self.conf.interval_length)
        self.assertEqual(30, self.conf.service_check_timeout)

    def test_includes_without_value(self):
        self.load('', 'cfg_file\ncfg_dir\ntriggers_dir\ncfg_file=nope.cfg')
        for (line, name) in enumerate(('cfg_file', 'cfg_dir', 'triggers_dir'), 4):
            self.assert_refused(name, 'no = sign', 'shinken.cfg:%d' % line)
        self.assert_refused('nope.cfg', 'Cannot open')

    def test_log_level(self):
        for level, expected in (('info', 20), ('ERROR', 40), ('10', 10)):
            self.load("define host{\n use gen-host\n host_name h\n}\n", 'log_level=%s' % level)
            self.assert_correct()
            self.assertEqual(expected, self.conf.log_level)
        self.load('', 'log_level=FOO')
        self.assert_refused('log_level', "'FOO'", 'WARNING', 'shinken.cfg:4')

    def daemon_with(self, content):
        ini = os.path.join(os.path.dirname(self.write_conf('')), 'daemon.ini')
        with open(ini, 'wb') as fd:
            fd.write(content if isinstance(content, bytes) else content.encode('utf-8'))
        return Daemon('test', ini, False, False, False, '')

    def assert_daemon_refuses(self, content, *texts):
        daemon = self.daemon_with(content)
        with mock.patch('shinken.daemon.logger.error') as error:
            with self.assertRaises(SystemExit) as stop:
                daemon.parse_config_file()
        self.assertEqual(2, stop.exception.code)
        message = error.call_args[0][0] % error.call_args[0][1:]
        for text in texts + ('daemon.ini',):
            self.assertIn(text, message)

    def test_log_level_of_a_daemon(self):
        daemon = self.daemon_with('[daemon]\nlog_level=info\n')
        daemon.parse_config_file()
        self.assertEqual(logging.INFO, daemon.log_level)
        self.assert_daemon_refuses('[daemon]\nlog_level=FOO\n', 'log_level', "'FOO'", 'WARNING')

    def test_ini_file_of_the_2_4(self):
        daemon = self.daemon_with(
            '[daemon]\n#-- Network --\nuse_ssl=0\nport=1   ; the port; really\n'
            'port=7768 ; the last one wins\nuse_ssl=1 ; ssl on\n; alone\n'
            'workdir=/tmp/a;b\npidfile=%(workdir)s/a.pid ; \u00e9t\u00e9\n'
            '[daemon]\nmax_queue_size=3\n')
        Daemon.properties['port'] = IntegerProp(default=0)
        self.addCleanup(Daemon.properties.pop, 'port')
        daemon.parse_config_file()
        self.assertEqual(7768, daemon.port)
        self.assertIs(True, daemon.use_ssl)
        self.assertEqual('/tmp/a;b', daemon.workdir)
        self.assertEqual('/tmp/a;b/a.pid', daemon.pidfile)
        self.assertEqual(3, daemon.max_queue_size)

    def test_bad_ini_file(self):
        self.assert_daemon_refuses('port=7768\n', 'port=7768')
        self.assert_daemon_refuses('[daemon]\nport\n', 'port')
        self.assert_daemon_refuses('[demon]\nport=1\n', "'daemon'")
        self.assert_daemon_refuses('[daemon]\nlocal_log=100%\n', "'%'")
        self.assert_daemon_refuses('[daemon]\nlocal_log=%(nothing)s\n', "'nothing'")
        self.assert_daemon_refuses(b'[daemon]\n# \xe9t\xe9\nport=1\n', 'decode')
        self.assert_daemon_refuses('', 'missing')


if __name__ == '__main__':
    unittest.main()
