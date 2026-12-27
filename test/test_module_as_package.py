import os
import sys
import tempfile
import textwrap
import unittest
from os.path import abspath, dirname, join
from unittest import mock

from shinken.modulesmanager import ModulesManager
from shinken.objects.module import Module

modules_dir = join(dirname(abspath(__file__)), 'test_module_as_package')

# Written before the modules were packages: finds its own files as top-level modules
OLD_STYLE_MODULE = textwrap.dedent('''
    import helpers_of_%(name)s as helpers
    from shinken.basemodule import BaseModule

    properties = {'daemons': ['broker'], 'type': '%(name)s', 'external': False}

    def get_instance(plugin):
        return BaseModule(plugin)
    ''')


class TestModulesAsPackages(unittest.TestCase):
    ''' Test to make sure that we correctly import shinken modules.
    '''

    def setUp(self):
        # Loading modules changes both of them
        for patch in (mock.patch.object(sys, 'path', sys.path[:]),
                      mock.patch.dict(sys.modules)):
            patch.start()
            self.addCleanup(patch.stop)

    def load(self, directory, *types):
        confs = [Module({'module_name': 'my-' + name, 'module_type': name}) for name in types]
        manager = ModulesManager('broker', directory, confs)
        manager.load_and_init()
        self.assertEqual(len(types), len(manager.instances))
        return {mod.properties['type']: mod for mod in manager.imported_modules}

    def test_conflicting_modules(self):
        loaded = self.load(modules_dir, 'modA', 'modB')
        self.assertEqual({'modA', 'modB'}, set(loaded))
        for mod in loaded.values():
            self.assertEqual(mod.expected_helpers_X, mod.helpers_X)
        self.assertNotEqual(loaded['modA'].helpers_X, loaded['modB'].helpers_X)

    def test_several_old_style_modules(self):
        """Each one is imported as 'module': the second one was the first one again"""
        with tempfile.TemporaryDirectory() as directory:
            for name in ('oldA', 'oldB'):
                os.mkdir(join(directory, name))
                with open(join(directory, name, 'module.py'), 'w') as fd:
                    fd.write(OLD_STYLE_MODULE % {'name': name})
                with open(join(directory, name, 'helpers_of_%s.py' % name), 'w') as fd:
                    fd.write('X = %r\n' % name)
            loaded = self.load(directory, 'oldA', 'oldB')
        self.assertEqual({'oldA': 'oldA', 'oldB': 'oldB'},
                         {name: mod.helpers.X for name, mod in loaded.items()})


if __name__ == '__main__':
    unittest.main()
