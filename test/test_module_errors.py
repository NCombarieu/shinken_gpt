#!/usr/bin/env python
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

"""A module or a worker that raises is logged with its original traceback.

The error handlers themselves used to fail (AttributeError on StringIO) and
took the daemon down instead of putting the module in the restart queue.
"""

import logging
import types
import unittest
from unittest import mock

from shinken.basemodule import BaseModule
from shinken.daemons.arbiterdaemon import Arbiter
from shinken.log import logger
from shinken.modulesmanager import ModulesManager
from shinken.objects.module import Module
from shinken.scheduler import Scheduler
from shinken.worker import Worker


class BrokenModule(BaseModule):
    def fail(self, *args):
        raise RuntimeError('the original error')

    init = hook_save_retention = get_objects = fail


class TestModuleErrors(unittest.TestCase):

    def setUp(self):
        self.logs = []
        handler = logging.Handler()
        handler.emit = lambda record: self.logs.append(record.getMessage())
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)

    def assert_original_error_is_logged(self):
        self.assertTrue([log for log in self.logs
                         if 'Traceback' in log and 'RuntimeError: the original error' in log],
                        self.logs)

    def get_manager(self):
        conf = Module({'module_name': 'broken', 'module_type': 'broken'})
        code = types.SimpleNamespace(
            properties={'type': 'broken', 'daemons': ['scheduler'], 'external': False},
            get_instance=BrokenModule)
        manager = ModulesManager('scheduler', '/nonexistent', [conf])
        manager.modules_assoc = [(conf, code)]
        return manager

    def test_module_without_type_is_not_loaded(self):
        good = Module({'module_name': 'good', 'module_type': 'broken'})
        manager = ModulesManager('scheduler', '/nonexistent', [])
        manager.set_modules([Module({'module_name': 'bad'}), good])
        self.assertEqual([good], manager.modules)
        self.assertTrue([log for log in self.logs if 'bad has no module_type' in log], self.logs)

    def test_module_failing_in_init_will_be_restarted(self):
        manager = self.get_manager()
        inst, = manager.get_instances()
        self.assertEqual([inst], manager.to_restart)
        self.assertEqual([], manager.get_internal_instances())
        self.assert_original_error_is_logged()

    def test_module_failing_in_a_scheduler_hook_will_be_restarted(self):
        manager = self.get_manager()
        with mock.patch.object(BrokenModule, 'init', lambda self: None):
            inst, = manager.get_instances()
        scheduler = object.__new__(Scheduler)
        scheduler.sched_daemon = types.SimpleNamespace(modules_manager=manager)
        scheduler.hook_point('save_retention')
        self.assertEqual([inst], manager.to_restart)
        self.assert_original_error_is_logged()

    def test_module_failing_twice_is_restarted_once(self):
        manager = self.get_manager()
        with mock.patch.object(BrokenModule, 'init', mock.Mock()) as init:
            inst, = manager.get_instances()
            manager.set_to_restart(inst)
            manager.set_to_restart(inst)
            inst.last_init_try = 0
            init.reset_mock()
            manager.try_to_restart_deads()
            self.assertEqual(1, init.call_count)
        # Running: it must not be restarted again
        self.assertEqual([], manager.to_restart)

    def test_module_of_the_previous_configuration_is_not_restarted(self):
        manager = self.get_manager()
        old, = manager.get_instances()
        self.assertEqual([old], manager.to_restart)
        new, = manager.get_instances()
        self.assertEqual([new], manager.to_restart)

    def test_module_failing_to_give_its_objects_to_the_arbiter(self):
        manager = self.get_manager()
        with mock.patch.object(BrokenModule, 'init', lambda self: None):
            manager.get_instances()
        good = types.SimpleNamespace(get_name=lambda: 'good',
                                     get_objects=lambda: {'hosts': [{'host_name': 'srv'}]})
        manager.instances.append(good)
        arbiter = object.__new__(Arbiter)
        arbiter.modules_manager = manager
        arbiter.conf = types.SimpleNamespace(types_creations={'host': (None, None, 'hosts', True)})
        raw_objects = {}
        arbiter.load_modules_configuration_objects(raw_objects)
        self.assertEqual(['srv'], [h['host_name'] for h in raw_objects['host']])
        self.assert_original_error_is_logged()

    def test_worker_crash_is_logged(self):
        w = Worker(1, None, None, 1)

        def do_work(*args):
            raise RuntimeError('the original error')
        w.do_work = do_work
        self.assertRaises(RuntimeError, w.work, None, None, None)
        self.assert_original_error_is_logged()


if __name__ == '__main__':
    unittest.main()
