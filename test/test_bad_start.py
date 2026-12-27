#!/usr/bin/env python
# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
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

"""A daemon that cannot use its directories or its port says so and stops."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile

from http_test_server import unused_local_port
from shinken_test import ShinkenTest, time_hacker, unittest

from shinken.daemon import InvalidPidFile, InvalidWorkDir
from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken

# Nobody can create a directory there, not even root
IMPOSSIBLE_DIR = '/proc/DONOTEXISTS'


class DaemonBadStart:
    daemon_cls = None
    config_file = None

    def setUp(self):
        time_hacker.set_real_time()
        self.addCleanup(os.chdir, os.getcwd())  # a daemon goes to its workdir
        self.workdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.workdir)

    def create_daemon(self):
        return self.daemon_cls(self.config_file, False, True, False, None)

    def get_daemon(self):
        daemon = self.create_daemon()
        daemon.load_config_file()
        daemon.workdir = self.workdir
        daemon.port = unused_local_port()
        daemon.idontcareaboutsecurity = True  # the tests can run as root
        return daemon

    def test_bad_piddir(self):
        daemon = self.get_daemon()
        daemon.pidfile = os.path.join(IMPOSSIBLE_DIR, 'daemon.pid')
        with self.assertRaisesRegex(InvalidPidFile, IMPOSSIBLE_DIR):
            daemon.do_daemon_init_and_start(fake=True)

    def test_bad_workdir(self):
        daemon = self.get_daemon()
        daemon.workdir = IMPOSSIBLE_DIR
        with self.assertRaisesRegex(InvalidWorkDir, IMPOSSIBLE_DIR):
            daemon.do_daemon_init_and_start(fake=True)
        daemon.do_stop()  # nothing was started, and this is not an error


class TestBrokerBadStart(DaemonBadStart, ShinkenTest):
    daemon_cls = Broker
    config_file = 'etc/core/daemons/brokerd.ini'


class TestSchedulerBadStart(DaemonBadStart, ShinkenTest):
    daemon_cls = Shinken
    config_file = 'etc/core/daemons/schedulerd.ini'

    def test_port_not_free(self):
        with socket.create_server(('127.0.0.1', 0)) as busy:
            port = busy.getsockname()[1]
            config = os.path.join(self.workdir, 'schedulerd.ini')
            with open(config, 'w', encoding='utf-8') as fd:
                fd.write('[daemon]\nworkdir=%s\nlogdir=%s\npidfile=%s/schedulerd.pid\n'
                         'local_log=%s/schedulerd.log\nhost=127.0.0.1\nport=%d\n'
                         'idontcareaboutsecurity=1\nmodules_dir=%s\n'
                         % (self.workdir, self.workdir, self.workdir, self.workdir, port,
                            self.workdir))
            result = subprocess.run([sys.executable, '../bin/shinken-scheduler', '-c', config],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    timeout=30)
        self.assertEqual(2, result.returncode, result.stdout)
        self.assertIn('the port %d is not free' % port, result.stdout)


class TestPollerBadStart(DaemonBadStart, ShinkenTest):
    daemon_cls = Poller
    config_file = 'etc/core/daemons/pollerd.ini'

    def create_daemon(self):
        return self.daemon_cls(self.config_file, False, True, False, None, '')


class TestReactionnerBadStart(DaemonBadStart, ShinkenTest):
    daemon_cls = Reactionner
    config_file = 'etc/core/daemons/reactionnerd.ini'


class TestReceiverBadStart(DaemonBadStart, ShinkenTest):
    daemon_cls = Receiver
    config_file = 'etc/core/daemons/receiverd.ini'


class TestArbiterBadStart(DaemonBadStart, ShinkenTest):
    daemon_cls = Arbiter
    config_file = 'etc/core/shinken.cfg'

    def create_daemon(self):
        return self.daemon_cls([self.config_file], False, True, False, False, None)


if __name__ == '__main__':
    unittest.main()
