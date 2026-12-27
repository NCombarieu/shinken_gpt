#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The shinken command: packages, inventory and description of the objects."""

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Python 3.11.2, the one of Debian 12, lacks the filter that makes a tar archive safe
TAR_REFUSED = not hasattr(tarfile, 'data_filter')

PACKAGE = {
    'package.json': '{"name": "my-module", "version": "1.0"}',
    'module/__init__.py': '',
    'module/module.py': 'VERSION = 1\n',
    'module/lib/tool.py': '',
    'module/__pycache__/x.pyc': '',
    'etc/modules/my-module.cfg': 'define module {\n}\n',
    'pack/linux.cfg': '# pack\n',
    'libexec/check_it': '#!/bin/sh\n',
    'share/logo.txt': 'logo\n',
}


class TestCli(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='shinken-cli-')
        self.addCleanup(shutil.rmtree, self.dir)
        self.modules_dir = self.path('lib', 'modules')
        self.write('etc/shinken.cfg', '#modules_dir=/no\nmodules_dir = %s ; where\nlog_level=INFO\n'
                   % self.modules_dir)
        self.write('shinken.ini', '[paths]\netc = %(dir)s/etc\nlib = %(dir)s/lib\n'
                   'libexec = %%(lib)s/libexec\n[shinken.io]\nproxy =\n' % {'dir': self.dir})

    def path(self, *names):
        return os.path.join(self.dir, *names)

    def write(self, name, content):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), 'w', encoding='utf-8') as handle:
            handle.write(content)

    def run_cli(self, *args, code=0, home=None):
        """Run the command, and return what it writes."""
        options = [] if home else ['-c', self.path('shinken.ini')]
        # The command must be usable without the default configuration of this machine
        result = subprocess.run(
            [sys.executable, os.path.join(REPO, 'bin', 'shinken')] + options + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=50,
            env=dict(os.environ, HOME=home or self.dir))
        self.assertNotIn('Traceback', result.stdout)
        self.assertEqual(code, result.returncode, result.stdout)
        return result.stdout

    def package(self, files=PACKAGE, name='package'):
        for path, content in files.items():
            self.write(name + '/' + path, content)
        return self.path(name)

    def installed(self):
        """The files, without the ones of the test itself."""
        found = {}
        for top in ('etc', 'lib'):
            for directory, _, files in os.walk(self.path(top)):
                for name in files:
                    path = os.path.join(directory, name)
                    with open(path, encoding='utf-8') as handle:
                        found[os.path.relpath(path, self.dir)] = handle.read()
        del found['etc/shinken.cfg']
        return found

    EXPECTED = {
        'lib/modules/my_module/__init__.py': '',
        'lib/modules/my_module/module.py': 'VERSION = 1\n',
        'lib/modules/my_module/lib/tool.py': '',
        'etc/modules/my-module.cfg': 'define module {\n}\n',
        'etc/packs/my-module/linux.cfg': '# pack\n',
        'lib/libexec/check_it': '#!/bin/sh\n',
        'lib/share/logo.txt': 'logo\n',
        'lib/inventory/my-module/package.json': PACKAGE['package.json'],
    }

    def check_installed(self):
        installed = self.installed()
        content = json.loads(installed.pop('lib/inventory/my-module/content.json'))
        self.assertEqual(self.EXPECTED, installed)
        self.assertEqual({self.path(name) for name in self.EXPECTED if 'inventory' not in name},
                         {entry['name'] for entry in content})

    def tar(self, members):
        """An archive with exactly these members: (name, content or TarInfo attributes)."""
        archive = self.path('package.tar.gz')
        with tarfile.open(archive, 'w:gz') as handle:
            for name, content in members:
                info = tarfile.TarInfo(name)
                if isinstance(content, dict):
                    for key, value in content.items():
                        setattr(info, key, value)
                    handle.addfile(info)
                else:
                    info.size = len(content)
                    handle.addfile(info, io.BytesIO(content.encode()))
        return archive

    # ------------------------------------------------------------------
    # Good packages
    # ------------------------------------------------------------------
    def test_directory(self):
        package = self.package()
        os.chmod(self.path('package', 'module', 'module.py'), 0o600)
        os.chmod(self.path('package', 'module', 'lib'), 0o700)
        output = self.run_cli('install', '--local', package)
        self.check_installed()
        self.assertIn('Installed: ' + self.path('lib/modules/my_module/module.py'), output)
        # The daemons do not run as root: they must read them
        for name, mode in (('lib/modules/my_module/module.py', 0o644),
                           ('lib/modules/my_module/lib', 0o755),
                           ('lib/modules/my_module', 0o755), ('lib/libexec/check_it', 0o755)):
            self.assertEqual(mode, stat.S_IMODE(os.stat(self.path(name)).st_mode), name)
        output = self.run_cli('inventory')
        self.assertIn('my-module\n', output)
        self.assertIn('(f)' + self.path('lib/libexec/check_it'), output)

    def test_archives(self):
        for root in ('', './', 'my-module-1.0/'):
            for kind in ('tar', 'zip'):
                for name in ('lib', 'etc/modules', 'etc/packs'):
                    shutil.rmtree(self.path(name), ignore_errors=True)
                if kind == 'tar':
                    archive = self.tar([(root + name, text) for name, text in PACKAGE.items()])
                else:
                    archive = self.path('package.zip')
                    with zipfile.ZipFile(archive, 'w') as handle:
                        for name, text in PACKAGE.items():
                            handle.writestr(root + name, text)
                if kind == 'tar' and TAR_REFUSED:
                    self.check_refused(archive, '')
                    continue
                self.run_cli('install', archive, '--local')
                self.check_installed()

    def test_already_installed(self):
        package = self.package()
        self.run_cli('install', '--local', package)
        self.write('etc/modules/my-module.cfg', 'mine')
        self.write('lib/modules/my_module/removed_in_v2.py', '')
        self.write('package/module/module.py', 'VERSION = 2\n')
        self.assertIn('already installed', self.run_cli('install', '--local', package, code=2))
        self.assertEqual('VERSION = 1\n', self.installed()['lib/modules/my_module/module.py'])

        self.run_cli('update', '--local', package)
        installed = self.installed()
        self.assertEqual('VERSION = 2\n', installed['lib/modules/my_module/module.py'])
        self.assertNotIn('lib/modules/my_module/removed_in_v2.py', installed)
        self.assertEqual('mine', installed['etc/modules/my-module.cfg'])

        self.run_cli('install', '--local', '--force', package)
        self.assertEqual('define module {\n}\n', self.installed()['etc/modules/my-module.cfg'])
        # Nothing remains of the replacement
        self.assertEqual(['my_module'], os.listdir(self.modules_dir))

    def test_configuration_of_the_administrator(self):
        """A first installation must not replace his files."""
        self.write('etc/modules/my-module.cfg', 'mine')
        self.assertIn('Kept: ', self.run_cli('install', '--local', self.package()))
        self.assertEqual('mine', self.installed()['etc/modules/my-module.cfg'])

    def test_directories(self):
        package = self.package()
        self.run_cli('install', '--local', package, '--modules-dir', self.path('m'),
                     '--etc-dir', self.path('e'))
        self.assertTrue(os.path.exists(self.path('m/my_module/module.py')))
        self.assertTrue(os.path.exists(self.path('e/modules/my-module.cfg')))
        # Without shinken.cfg: the one of the ini file
        os.unlink(self.path('etc/shinken.cfg'))
        self.write('shinken.ini', '[paths]\netc = %(dir)s/etc\nlib = %(dir)s/lib\n'
                   'libexec = %(dir)s\nmodules = %(dir)s/ini\n' % {'dir': self.dir})
        self.run_cli('install', '--local', package)
        self.assertTrue(os.path.exists(self.path('ini/my_module/module.py')))

    # ------------------------------------------------------------------
    # Bad ones
    # ------------------------------------------------------------------
    def check_refused(self, source, message):
        if TAR_REFUSED and os.path.isfile(source) and not zipfile.is_zipfile(source):
            message = 'please extract it and install the directory'
        self.assertIn(message, self.run_cli('install', '--local', source, code=2))
        self.assertEqual({}, self.installed())
        self.assertLessEqual(set(os.listdir(self.dir)),
                             {'etc', 'lib', 'shinken.ini', 'package', 'package.tar.gz',
                              'package.zip', '.shinken.history'})

    def test_bad_names(self):
        for name in ('../evil', '/evil', '..', '.', '.evil', 'a/b', 'a b', '', 'x\n', 1, None,
                     ['a'], '-a'):
            package = self.package(dict(PACKAGE, **{'package.json': json.dumps({'name': name})}))
            self.check_refused(package, 'Bad name in the package.json file')

    def test_bad_package_json(self):
        for content in ('', '{', '[]', '"name"', '{}', '1', 'null'):
            package = self.package(dict(PACKAGE, **{'package.json': content}))
            self.check_refused(package, 'Bad package.json file')
        os.unlink(self.path('package', 'package.json'))
        self.check_refused(package, 'There is no package.json file')
        self.check_refused(self.tar([('module/module.py', '')]), 'There is no package.json file')

    def test_bad_sources(self):
        self.check_refused(self.path('missing'), 'No such directory or archive')
        self.write('package.zip', 'not an archive')
        self.check_refused(self.path('package.zip'), 'Cannot extract the archive')
        with open(self.tar(list(PACKAGE.items())), 'r+b') as handle:
            handle.truncate(100)
        self.check_refused(self.path('package.tar.gz'), 'Cannot extract the archive')
        self.check_refused(self.package({'package.json': '{"name": "x"}'}), 'nothing to install')

    def test_unsafe_archives(self):
        package = list(PACKAGE.items())
        outside = os.path.relpath(self.path('evil'), '/')
        for member, message in (
                (('../../evil', 'x'), 'Cannot extract'),
                (('module/../../evil', 'x'), 'Cannot extract'),
                (('module/x', {'type': tarfile.SYMTYPE, 'linkname': '/etc'}), 'Links are not'),
                (('module/x', {'type': tarfile.SYMTYPE, 'linkname': '../..'}), 'Links are not'),
                (('module/x', {'type': tarfile.LNKTYPE, 'linkname': outside}), 'Links are not'),
                (('module/x', {'type': tarfile.FIFOTYPE}), 'Cannot extract'),
                (('module/x', {'type': tarfile.CHRTYPE, 'devmajor': 1, 'devminor': 3}),
                 'Cannot extract')):
            self.check_refused(self.tar(package + [member]), message)
        archive = self.path('package.zip')
        link = zipfile.ZipInfo('module/x')
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for member, message in (('../evil', 'Unsafe path'), ('/evil', 'Unsafe path'),
                                (link, 'Links are not')):
            with zipfile.ZipFile(archive, 'w') as handle:
                for name, content in package:
                    handle.writestr(name, content)
                handle.writestr(member, '/etc')
            self.check_refused(archive, message)

    def test_absolute_name(self):
        """The first slash is ignored, as tar does."""
        archive = self.tar(list(PACKAGE.items()) + [(self.path('evil'), 'x')])
        self.run_cli('install', '--local', archive, code=2 if TAR_REFUSED else 0)
        self.assertFalse(os.path.exists(self.path('evil')))

    def test_link_in_a_directory(self):
        package = self.package()
        os.symlink('/etc', os.path.join(package, 'module', 'x'))
        self.assertIn('Links to a directory',
                      self.run_cli('install', '--local', package, code=2))
        self.assertEqual({}, self.installed())
        self.assertEqual([], os.listdir(self.modules_dir))

    # ------------------------------------------------------------------
    # The other commands
    # ------------------------------------------------------------------
    def test_removed_commands(self):
        """Scripts must see that they do not work."""
        for args in (['install', 'webui'], ['install'], ['install', '--local'], ['update', 'x'],
                     ['publish'], ['publish', '.'], ['search', 'all'], ['search']):
            self.assertIn('shinken.io does not exist any more', self.run_cli(*args, code=2))
        for args in (['doc-compile'], ['doc-serve'], ['doc-serve', '--port', '8080']):
            self.assertIn('Markdown', self.run_cli(*args, code=2))
        self.assertEqual({}, self.installed())

    def test_inventory(self):
        self.assertEqual('', self.run_cli('inventory'))
        self.assertIn('foo is not installed', self.run_cli('inventory', 'foo', code=2))

    def test_desc(self):
        for args in (['desc'], ['desc', 'host'], ['desc', 'hosts'], ['desc', '--cls', 'host']):
            lines = self.run_cli(*args).splitlines()
            self.assertIn('host_name (required)', lines)
            self.assertIn('max_check_attempts (1)', lines)
            self.assertNotIn('service_description (required)', lines)
        self.assertIn('service_description (required)', self.run_cli('desc', 'service'))
        self.assertIn('host:\n', self.run_cli('desc', 'host', 'service'))
        self.assertIn('Unknown type foo', self.run_cli('desc', 'foo', code=2))

    def test_without_ini_file(self):
        """The default paths are used."""
        home = self.path('home')
        os.mkdir(home)
        self.assertIn('No such directory or archive',
                      self.run_cli('install', '--local', '/nonexistent', code=2, home=home))
        self.run_cli('--init', home=home)
        with open(os.path.join(home, '.shinken.ini')) as handle:
            content = handle.read()
        self.assertIn('modules = ', content)
        self.assertNotIn('shinken.io', content)
        self.run_cli('desc', home=home)

    def test_bad_ini_file(self):
        for content in ('garbage', '[paths]\nlib = %(missing)s/x\n'):
            self.write('shinken.ini', content)
            self.assertIn('Cannot read', self.run_cli('inventory', code=2))

    def test_bad_arguments(self):
        output = self.run_cli('install', 'a', 'b', code=2)
        self.assertIn('usage: shinken install', output)


if __name__ == '__main__':
    unittest.main()
