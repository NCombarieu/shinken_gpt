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

"""A daemon whose main loop raised must exit, even with external modules.

It stayed alive to wait for the processes of its modules, and its http thread
answered the ping: nothing showed that the daemon did not work any more.
"""

import os
import signal
import subprocess
import sys
import unittest
from multiprocessing.managers import SyncManager

from shinken.daemons.brokerdaemon import Broker
from shinken.modulesmanager import ModulesManager

SCRIPT = '''
import signal
import time
from multiprocessing import Process

from shinken.daemons.%(module)s import %(cls)s


def module(ignore_sigterm):
    if ignore_sigterm:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    print("module started", flush=True)
    time.sleep(120)


def main_loop():
    for ignore_sigterm in (False, True):
        Process(target=module, args=(ignore_sigterm,)).start()
    time.sleep(0.5)
    raise RuntimeError("the main loop is broken")


daemon = %(cls)s(%(args)s)
daemon.debug = False
daemon.load_config_file = main_loop
daemon.main()
'''


class TestDaemonUnrecoverable(unittest.TestCase):

    def test_exit_with_external_modules(self):
        common = 'None, False, False, False, None'
        procs = {}
        for module, cls, args in (
                ('arbiterdaemon', 'Arbiter', '[""], False, False, False, None, None'),
                ('schedulerdaemon', 'Shinken', common), ('receiverdaemon', 'Receiver', common),
                ('brokerdaemon', 'Broker', common),
                ('pollerdaemon', 'Poller', common + ', None')):
            procs[cls] = subprocess.Popen(
                [sys.executable, '-c', SCRIPT % {'module': module, 'cls': cls, 'args': args}],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
            self.addCleanup(self.kill, procs[cls])
        for cls, proc in procs.items():
            try:
                output = proc.communicate(timeout=30)[0].decode()
            except subprocess.TimeoutExpired:
                self.fail('%s: still alive' % cls)
            self.assertEqual(1, proc.returncode, output)
            self.assertIn('RuntimeError: the main loop is broken', output)

    # Do not leave the modules behind
    def kill(self, proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()

    def test_killed_manager(self):
        """The kernel killed the process of the queues, alone: the broker went on without
        Livestatus, that it could not start again."""
        daemon = Broker(None, False, False, False, None)
        daemon.modules_manager = ModulesManager('broker', '', [])
        daemon.manager = SyncManager(('127.0.0.1', 0))
        daemon.manager.start()
        self.addCleanup(daemon.manager.shutdown)
        daemon.modules_manager.load_manager(daemon.manager)
        daemon.check_and_del_zombie_modules()
        daemon.manager._process.kill()
        daemon.manager._process.join()
        with self.assertRaisesRegex(RuntimeError, 'was killed'):
            daemon.check_and_del_zombie_modules()
        # The queues of the modules of the arbiter are not there. A spare one died as it took the
        # lead: nothing looks at this before
        daemon.modules_manager.load_manager(None)
        daemon.check_and_del_zombie_modules()


if __name__ == '__main__':
    unittest.main()
