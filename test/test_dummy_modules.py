#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The modules that a developer copies to begin his own one must work."""

import os
import queue
from unittest import mock

from shinken_test import ShinkenTest, unittest

from shinken.brok import Brok
from shinken.check import Check
from shinken.message import Message
from shinken.modulesmanager import ModulesManager
from shinken.objects.module import Module

MODULES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'modules')


class TestDummyModules(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_1r_1h_1s.cfg')

    def load_module(self, name, daemon):
        manager = ModulesManager(daemon, MODULES_DIR, [])
        manager.set_modules([Module({'module_name': name, 'module_type': name})])
        manager.load_and_init()
        self.assertEqual([name], [inst.get_name() for inst in manager.instances])
        self.assertEqual([], manager.to_restart)
        return manager.instances[0]

    def test_all(self):
        names = {name for name in os.listdir(MODULES_DIR) if name.startswith('dummy_')}
        self.assertEqual({'dummy_arbiter', 'dummy_broker', 'dummy_broker_external',
                          'dummy_poller', 'dummy_scheduler'}, names)
        for name in names:
            self.load_module(name, name.split('_')[1])

    def test_broker(self):
        module = self.load_module('dummy_broker', 'broker')
        host = self.sched.hosts.find_by_name('test_host_0')
        with mock.patch(module.__module__ + '.logger') as logger:
            module.manage_brok(host.get_check_result_brok())
            module.manage_brok(Brok('unknown', {}))
        logger.info.assert_called_once_with(mock.ANY, 'test_host_0', 'PENDING')

    def test_scheduler(self):
        """The retention hooks have the names that the scheduler looks for."""
        module = self.load_module('dummy_scheduler', 'scheduler')
        self.sched.sched_daemon.modules_manager.instances = [module]
        with mock.patch(module.__module__ + '.logger') as logger:
            self.sched.hook_point('save_retention')
            logger.info.assert_called_once_with(mock.ANY, len(self.sched.hosts))
            self.sched.hook_point('load_retention')
            self.assertEqual(2, logger.info.call_count)
        self.assertEqual([], self.sched.sched_daemon.modules_manager.to_restart)

    def test_arbiter(self):
        module = self.load_module('dummy_arbiter', 'arbiter')
        self.assertEqual({'hosts'}, set(module.get_objects()))
        module.from_q = queue.Queue()
        module.do_loop_turn()
        self.assertTrue(module.from_q.get().cmd_line)

    def test_poller(self):
        module = self.load_module('dummy_poller', 'poller')
        checks, results, control = queue.Queue(), queue.Queue(), queue.Queue()
        check = Check('queue', 'check_dummy', None, 0)
        checks.put(Message(id=0, type='Do', data=check))
        control.put(Message(id=0, type='Die'))
        module.work(checks, results, control)
        self.assertEqual((2, 'done', 'All is NOT SO well'),
                         (check.exit_status, check.status, check.output))
        self.assertIs(check, results.get(block=False))


if __name__ == '__main__':
    unittest.main()
