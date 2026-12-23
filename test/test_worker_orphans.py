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

"""Workers and modules of a daemon killed with SIGKILL must not survive it.

Orphan workers and external modules used to keep the copy of the daemon
listening socket, so the restarted daemon failed with PortNotFree.
"""

import os
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FAKE_DAEMON = r'''
import sys, threading, time
from multiprocessing import Queue
from shinken.http_daemon import HTTPDaemon
from shinken.worker import Worker

port = int(sys.argv[1])
daemon = HTTPDaemon('127.0.0.1', port, 'cheroot', False, None, None, None, False, 2)
threading.Thread(target=daemon.run, daemon=True).start()
deadline = time.time() + 20
while getattr(daemon.srv.srv, 'socket', None) is None and time.time() < deadline:
    time.sleep(0.05)
w = Worker(1, Queue(), Queue(), 1, mortal=False, loaded_into='test', http_daemon=daemon)
w.start()
print(w._process.pid, flush=True)
time.sleep(600)
'''

FAKE_DAEMON_WITH_MODULE = r'''
import os, socket, sys, threading, time
import shinken.http_daemon
from shinken.basemodule import BaseModule
from shinken.http_daemon import HTTPDaemon
from shinken.log import logger, BrokHandler
from shinken.objects.module import Module

port = int(sys.argv[1])

class ExternalModule(BaseModule):
    def main(self):
        kept = 0
        for fd in os.listdir('/proc/self/fd'):
            try:
                sock = socket.socket(fileno=os.dup(int(fd)))
            except OSError:
                continue
            kept += sock.family == socket.AF_INET and sock.getsockname()[1] == port
            sock.close()
        kept_handlers = len([h for h in logger.handlers if isinstance(h, BrokHandler)])
        print(os.getpid(), kept, kept_handlers, flush=True)
        while True:
            time.sleep(1)

daemon = HTTPDaemon('127.0.0.1', port, 'cheroot', False, None, None, None, False, 2)
shinken.http_daemon.daemon_inst = daemon
threading.Thread(target=daemon.run, daemon=True).start()
deadline = time.time() + 20
while getattr(daemon.srv.srv, 'socket', None) is None and time.time() < deadline:
    time.sleep(0.05)
logger.addHandler(BrokHandler(None))
conf = Module({'module_name': 'external', 'module_type': 'external'})
conf.properties = {'external': True}
ExternalModule(conf).start()
time.sleep(600)
'''


def real_sleep(delay):
    # time.sleep()/time.time() may be replaced by the fake clock of
    # shinken_test: use the monotonic clock and an Event to really wait
    threading.Event().wait(delay)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie is dead enough: check its state when /proc is available
    try:
        with open('/proc/%d/stat' % pid) as fd:
            return fd.read().split(')')[-1].split()[0] != 'Z'
    except OSError:
        return True


def port_is_free(port):
    s = socket.socket()
    try:
        s.bind(('127.0.0.1', port))
        return True
    except OSError:
        return False
    finally:
        s.close()


@unittest.skipUnless(hasattr(os, 'fork'), 'POSIX only')
class TestWorkerOrphans(unittest.TestCase):

    def check_child_dies_with_killed_daemon(self, code):
        """Run a fake daemon that prints the pid of its child, then kill it.

        Return what the daemon printed after the pid.
        """
        port = free_port()
        env = dict(os.environ)
        env['PYTHONPATH'] = ROOT + os.pathsep + env.get('PYTHONPATH', '')
        parent = subprocess.Popen([sys.executable, '-c', code, str(port)],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  env=env, cwd=ROOT)
        child_pid = None
        try:
            # The logs of the module are written on the same output
            line = b''
            while not line[:1].isdigit():
                line = parent.stdout.readline()
                self.assertTrue(line, 'the daemon did not start')
            child_pid, *others = [int(word) for word in line.split()]
            self.assertTrue(pid_alive(child_pid))
            self.assertFalse(port_is_free(port))

            parent.send_signal(signal.SIGKILL)
            parent.wait(timeout=10)

            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and (pid_alive(child_pid) or
                                                    not port_is_free(port)):
                real_sleep(0.1)
            self.assertFalse(pid_alive(child_pid), 'the child survived its daemon')
            self.assertTrue(port_is_free(port), 'daemon port still bound')
            return others
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait()
            if child_pid is not None and pid_alive(child_pid):
                os.kill(child_pid, signal.SIGKILL)
            parent.stdout.close()

    def test_workers_die_with_killed_daemon(self):
        self.check_child_dies_with_killed_daemon(FAKE_DAEMON)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'needs /proc')
    def test_external_modules_die_with_killed_daemon(self):
        sockets, brok_handlers = self.check_child_dies_with_killed_daemon(FAKE_DAEMON_WITH_MODULE)
        self.assertEqual(0, sockets, 'the module kept the listening socket')
        self.assertEqual(0, brok_handlers, 'the module kept its logs as broks in memory')


if __name__ == '__main__':
    unittest.main()
