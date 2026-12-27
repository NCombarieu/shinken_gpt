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

"""A scheduler gets its first configuration from a real arbiter.

The scheduler lives in the process of the test, that can look inside. The
arbiter is started with -d: it leaves the process group of the test and only its
pid file tells how to stop it.
"""

import os
import signal
import subprocess
import sys
import time

import bottle
import conf_from_text
from http_test_server import unused_local_port
from shinken_test import time_hacker, unittest

from shinken import http_client, http_daemon
from shinken.daemons.schedulerdaemon import Shinken
from shinken.log import logger

DAEMONS = """
define arbiter{
    arbiter_name        arbiter-1
    address             localhost
    port                %(arbiter)d
}
define scheduler{
    scheduler_name      scheduler-1
    address             localhost
    port                %(scheduler)d
}
define poller{
    poller_name         poller-1
    address             localhost
    port                %(poller)d
}
define poller{
    poller_name         poller-ssl
    address             localhost
    port                %(poller)d
    use_ssl             1
}
define reactionner{
    reactionner_name    reactionner-1
    address             localhost
    port                %(reactionner)d
    passive             1
}
define broker{
    broker_name         broker-1
    address             localhost
    port                %(broker)d
}
define host{
    use                 gen-host
    host_name           srv1
    address             127.0.0.1
    contacts            admin
}
define service{
    use                 gen-service
    host_name           srv1
    service_description disks
    contacts            admin
}
""" + conf_from_text.contacts('admin')

ARBITER_FUNCTIONS = {
    'get_external_commands', 'get_running_id', 'got_conf', 'have_conf', 'ping', 'push_broks',
    'push_host_names', 'put_conf', 'remove_from_conf', 'run_external_commands', 'set_log_level',
    'wait_new_conf', 'what_i_managed'}
SATELLITE_FUNCTIONS = {'get_checks', 'put_results', 'fill_initial_broks', 'get_broks'}


def is_running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with open('/proc/%d/stat' % pid) as fd:  # a zombie is dead
        return fd.read().rpartition(')')[2].split()[0] != 'Z'


@unittest.skipUnless(sys.platform.startswith('linux'), 'needs /proc')
class TestSchedulerInit(conf_from_text.ConfFromText):

    def setUp(self):
        time_hacker.set_real_time()
        self.ports = {name: unused_local_port()
                      for name in ('arbiter', 'scheduler', 'poller', 'reactionner', 'broker')}
        self.config = self.write_conf(DAEMONS % self.ports)
        self.arbiter_pidfile = os.path.join(self.conf_dir, 'arbiterd.pid')
        with open(self.config, 'a', encoding='utf-8') as fd:
            fd.write('lock_file=%s\nworkdir=%s\nlocal_log=%s/arbiterd.log\n'
                     'modules_dir=%s\nidontcareaboutsecurity=1\n'
                     % (self.arbiter_pidfile, self.conf_dir, self.conf_dir, self.conf_dir))

    def keep_the_process_as_it_is(self):
        """A daemon changes these for its whole process, here the one of all the tests"""
        self.addCleanup(os.chdir, os.getcwd())
        self.addCleanup(setattr, http_daemon, 'daemon_inst', http_daemon.daemon_inst)
        self.addCleanup(setattr, logger, 'handlers', logger.handlers[:])
        self.addCleanup(logger.setLevel, logger.level)
        self.addCleanup(http_client._client_defaults.update, dict(http_client._client_defaults))
        bottle.app.push()
        self.addCleanup(bottle.app.pop)

    def start_scheduler(self):
        path = os.path.join(self.conf_dir, 'schedulerd.ini')
        with open(path, 'w', encoding='utf-8') as fd:
            fd.write('[daemon]\nworkdir=%(dir)s\npidfile=%(dir)s/schedulerd.pid\n'
                     'local_log=%(dir)s/schedulerd.log\nhost=127.0.0.1\nport=%(port)d\n'
                     'modules_dir=%(dir)s\nidontcareaboutsecurity=1\n'
                     % {'dir': self.conf_dir, 'port': self.ports['scheduler']})
        daemon = Shinken(path, False, True, False, None)
        self.addCleanup(daemon.do_stop)
        daemon.load_config_file()
        daemon.do_daemon_init_and_start(fake=True)
        daemon.load_modules_manager()
        daemon.http_daemon.register(daemon.interface)
        return daemon

    def start_arbiter(self):
        self.addCleanup(self.stop_arbiter)
        arbiter = subprocess.run(
            [sys.executable, os.path.join('..', 'bin', 'shinken-arbiter'), '-c', self.config, '-d'],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
            cwd=os.path.dirname(os.path.abspath(__file__)))
        self.assertEqual(0, arbiter.returncode, arbiter.stdout)

    def stop_arbiter(self):
        """Returns if it stopped when asked to, and make sure that it is stopped"""
        try:
            with open(self.arbiter_pidfile) as fd:
                pid = int(fd.read())
        except (OSError, ValueError):  # not started, or already stopped
            return True
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if is_running(pid):
                os.killpg(os.getpgid(pid), sig)
            deadline = time.monotonic() + 10
            while is_running(pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            if not is_running(pid):
                return sig == signal.SIGTERM
        return False

    def arbiter_log(self):
        with open(os.path.join(self.conf_dir, 'arbiterd.log'), encoding='utf-8') as fd:
            return fd.read()

    def test_scheduler_init(self):
        self.keep_the_process_as_it_is()
        daemon = self.start_scheduler()
        self.assertLessEqual(ARBITER_FUNCTIONS, set(daemon.http_daemon.registered_fun))
        self.assertFalse(SATELLITE_FUNCTIONS & set(daemon.http_daemon.registered_fun))

        self.start_arbiter()
        deadline = time.monotonic() + 30
        while not daemon.new_conf and time.monotonic() < deadline:
            daemon.handleRequests(0.05)
        self.assertTrue(daemon.new_conf, self.arbiter_log())
        daemon.setup_new_conf()
        self.assertEqual(['srv1'], [host.host_name for host in daemon.sched.hosts])

        # The functions for the other daemons came without hiding the first ones
        self.assertLessEqual(ARBITER_FUNCTIONS | SATELLITE_FUNCTIONS,
                             set(daemon.http_daemon.registered_fun))

        # use_ssl makes the good uri, and the reactionners are set up like the pollers
        pollers = {poller['name']: poller for poller in daemon.pollers.values()}
        self.assertEqual({'poller-1': 'http://localhost:%(poller)d/' % self.ports,
                          'poller-ssl': 'https://localhost:%(poller)d/' % self.ports},
                         {name: poller['uri'] for name, poller in pollers.items()})
        reactionner, = daemon.reactionners.values()
        self.assertEqual('http://localhost:%(reactionner)d/' % self.ports, reactionner['uri'])

        # Only what comes before and after the main loop
        daemon.sched.must_run = False
        daemon.sched.run()
        service, = daemon.sched.services
        self.assertEqual(['check'], [check.is_a for check in daemon.sched.checks.values()
                                     if check.ref is service])

        # The scheduler only calls the passive satellites. This one does not answer.
        for poller in pollers.values():
            self.assertNotIn('con', poller)
        self.assertIsNone(reactionner['con'])

        self.assertTrue(self.stop_arbiter(), 'the arbiter did not stop on SIGTERM')
        self.assertFalse(os.path.exists(self.arbiter_pidfile), self.arbiter_log())


if __name__ == '__main__':
    unittest.main()
