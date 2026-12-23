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

"""The real daemons load the configurations that the real dispatcher makes for them."""

import pickle
import signal
import tempfile
import time
import unittest
from unittest import mock

import bottle
from fake_satellites import REFUSED, FakeSatellitesTest, daemon
from shinken_test import time_hacker

from shinken.daemons.arbiterdaemon import Arbiter
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken
from shinken.external_command import ExternalCommand
from shinken.http_client import HTTPNotReady
from shinken.macroresolver import MacroResolver

DAEMONS = {'scheduler-master': Shinken, 'poller-1': Poller, 'reactionner-1': Reactionner,
           'broker-1': Broker, 'receiver-1': Receiver}


class TestNewConf(FakeSatellitesTest):

    objects = FakeSatellitesTest.objects + daemon('receiver', 'receiver-1', 7773)

    def setUp(self):
        super().setUp()
        modules_dir = tempfile.TemporaryDirectory()
        self.addCleanup(modules_dir.cleanup)
        self.modules_dir = modules_dir.name
        for module in ('satellite', 'daemons.brokerdaemon'):
            patcher = mock.patch('shinken.%s.HTTPClient' % module, side_effect=REFUSED)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.tick()

    def create(self, name):
        args = [None, False, False, False, None]
        if name != 'receiver-1':
            args.append('')  # profile
        app = DAEMONS[name](*args)
        app.load_config_file()
        app.modules_dir = self.modules_dir
        app.http_daemon = mock.Mock()
        app.load_modules_manager()
        return app

    def put_conf(self, app, name):
        """As received by the daemon"""
        app.interface.put_conf(pickle.loads(pickle.dumps(self.daemons[name].confs[-1])))

    def test_a_received_configuration_is_managed(self):
        """Before it is loaded too, or the arbiter would give it to someone else"""
        for name in DAEMONS:
            with self.subTest(name):
                app = self.create(name)
                managed = self.link(name).managed_confs
                self.assertEqual([0], list(managed))
                self.assertEqual({}, app.interface.what_i_managed())
                self.put_conf(app, name)
                self.assertEqual(managed, app.interface.what_i_managed())
                self.assertFalse(app.interface.have_conf())
                app.setup_new_conf()
                self.assertEqual(managed, app.interface.what_i_managed())
                self.assertTrue(app.interface.have_conf())
                app.interface.wait_new_conf()
                self.assertEqual({}, app.interface.what_i_managed())
                self.assertFalse(app.interface.have_conf())

    def test_receiver_gets_its_configuration_once(self):
        app = self.create('receiver-1')
        self.assertFalse(app.interface.got_conf())
        self.put_conf(app, 'receiver-1')
        self.assertTrue(app.interface.got_conf())
        app.setup_new_conf()
        self.assertTrue(app.interface.got_conf())
        app.interface.wait_new_conf()
        self.assertFalse(app.interface.got_conf())

    def test_reload_with_another_scheduler(self):
        """The spare has the same configuration, with another address and flavor"""
        apps = {name: self.create(name) for name in DAEMONS if name != 'scheduler-master'}
        for name, app in apps.items():
            self.put_conf(app, name)
            app.setup_new_conf()
        self.kill('scheduler-master')
        self.tick(65)
        for name, app in apps.items():
            with self.subTest(name):
                self.assertEqual('scheduler-master', app.schedulers[0]['name'])
                self.put_conf(app, name)
                app.setup_new_conf()
                self.assertEqual([0], list(app.schedulers))
                self.assertEqual('scheduler-spare', app.schedulers[0]['name'])
                self.assertEqual('http://scheduler-spare:7768/', app.schedulers[0]['uri'])
                self.assertEqual(self.link(name).managed_confs, app.interface.what_i_managed())

    def test_restart_of_the_scheduler(self):
        """The satellites see another running id before the arbiter gives the configuration"""
        for name in ('poller-1', 'reactionner-1', 'receiver-1'):
            with self.subTest(name), mock.patch('shinken.satellite.HTTPClient') as client:
                con = client.return_value
                con.get.return_value = '1797772940.1'
                app = self.create(name)
                self.put_conf(app, name)
                app.new_conf['global']['direct_routing'] = True
                app.setup_new_conf()
                self.assertIs(con, app.schedulers[0]['con'])

                con.get.return_value = '1797779999.2'
                app.pynag_con_init(0)
                self.assertIs(con, app.schedulers[0]['con'])
                self.assertEqual(1797779999.2, app.schedulers[0]['running_id'])

    def test_receiver_and_restart_of_the_scheduler(self):
        """With direct_routing, no command is lost and the receiver goes on"""
        app = self.create('receiver-1')
        with mock.patch('shinken.satellite.HTTPClient') as client:
            con = client.return_value
            con.get.return_value = '1797772940.1'
            self.put_conf(app, 'receiver-1')
            app.new_conf['global']['direct_routing'] = True
            app.setup_new_conf()
            app.push_host_names(0, ['host-0'])

            con.get.return_value = '1797779999.2'
            con.post.side_effect = HTTPNotReady('503, No configuration is loaded')
            for date in (1, 2, 3):
                app.add(ExternalCommand('[%d] DISABLE_HOST_CHECK;host-0' % date))
                app.push_external_commands_to_schedulers()
            self.assertEqual(3, len(app.external_commands))

            con.post.side_effect = None
            app.add(ExternalCommand('[4] DISABLE_HOST_CHECK;host-0'))
            app.push_external_commands_to_schedulers()
            self.assertEqual(3, len(app.external_commands))
            self.assertEqual(['[4] DISABLE_HOST_CHECK;host-0'],
                             con.post.call_args.args[1]['cmds'])

    def test_scheduler(self):
        app = self.create('scheduler-master')
        self.put_conf(app, 'scheduler-master')
        app.setup_new_conf()
        self.assertEqual(['host-0', 'host-1', 'host-2', 'host-3'],
                         sorted(host.get_name() for host in app.sched.hosts))
        self.assertEqual('scheduler-master', app.sched.instance_name)
        self.assertEqual(['http://poller-1:7771/'], [p['uri'] for p in app.pollers.values()])
        self.assertEqual(['http://reactionner-1:7769/'],
                         [r['uri'] for r in app.reactionners.values()])

    def test_scheduler_gives_its_configuration_back_when_it_is_saved(self):
        """The arbiter waits for it before it gives the configuration to another one"""
        app = self.create('scheduler-master')
        self.put_conf(app, 'scheduler-master')
        managed = self.link('scheduler-master').managed_confs

        def run():
            self.assertEqual(managed, app.interface.what_i_managed())
            app.interface.wait_new_conf()
            # It must save its retention before the end of this function
            self.assertEqual(managed, app.interface.what_i_managed())
            self.assertFalse(app.interface.have_conf())
        with mock.patch.object(app.sched, 'run', side_effect=run) as run:
            app.do_loop_turn()
        run.assert_called_once_with()
        self.assertEqual({}, app.interface.what_i_managed())

    def run_scheduler(self, app, *turns):
        """Run the main loop of the scheduler until a new configuration or an order to stop.

        :param turns: what comes from the other daemons at each turn, functions
        """
        turns = list(turns)

        def handle_requests(timeout):
            time_hacker.time_warp(1)
            turns.pop(0)()
            return 0, [], 0

        def hook_point(name):
            if name == 'save_retention':
                self.retention = pickle.dumps(app.sched.get_retention_data())
                self.after_save()
            elif name == 'load_retention' and self.retention:
                app.sched.restore_retention_data(pickle.loads(self.retention))
        with mock.patch.object(app, 'handleRequests', handle_requests), \
                mock.patch.object(app.sched, 'hook_point', hook_point):
            app.do_loop_turn()
        self.assertEqual([], turns)
        return {host.get_name(): host for host in app.sched.hosts}

    def send_results(self, app, state):
        app.interface.run_external_commands(
            ['[%d] PROCESS_HOST_CHECK_RESULT;host-%d;%d;result' % (time.time(), i, state)
             for i in range(4)])

    @staticmethod
    def after_save():
        """What comes when the scheduler has just saved its retention"""

    def test_last_passive_results_of_the_scheduler(self):
        """Received just before a reload, a stop, or the order to give the configuration back"""
        for name, end in (
                ('reload', lambda: self.put_conf(app, 'scheduler-master')),
                ('stop', lambda: app.manage_signal(signal.SIGTERM, None)),
                ('give back', lambda: app.interface.wait_new_conf())):
            with self.subTest(name):
                self.retention = None
                app = self.create('scheduler-master')
                self.put_conf(app, 'scheduler-master')
                self.run_scheduler(app, lambda: self.send_results(app, 2), lambda: None,
                                   lambda: self.send_results(app, 2) or end())
                app = self.create('scheduler-master')
                self.put_conf(app, 'scheduler-master')
                hosts = self.run_scheduler(app, app.sched.die)
                self.assertEqual({('DOWN', 'HARD', 2, 'result')}, {
                    (h.state, h.state_type, h.attempt, h.output) for h in hosts.values()})
                # The notifications of this second result are sent by the next scheduler
                self.assertEqual(4, len(self.get_notifications(app)))

    @staticmethod
    def get_notifications(app):
        """Give the notifications to the reactionner"""
        return [a for a in app.sched.get_to_run_checks(do_actions=True, worker_name='reactionner-1')
                if a.is_a == 'notification']

    def test_notification_that_ends_during_a_reload(self):
        """The reactionner gives its result while the scheduler loads its new configuration"""
        self.retention = None
        app = self.create('scheduler-master')
        self.put_conf(app, 'scheduler-master')
        sent = []

        def after_save():
            for notification in sent:
                notification.status, notification.exit_status = 'done', 0
                notification.check_time = time.time()
                del notification.ref, notification.contact
            app.ichecks.put_results(sent)
        self.after_save = after_save
        self.run_scheduler(app, lambda: self.send_results(app, 2), lambda: None,
                           lambda: self.send_results(app, 2), lambda: None,
                           lambda: sent.extend(self.get_notifications(app)),
                           lambda: self.put_conf(app, 'scheduler-master'))
        self.assertEqual(4, len(sent))
        self.after_save = lambda: None
        again = []
        # Without its result, a notification is sent again after time_to_orphanage
        turns = [lambda: again.extend(self.get_notifications(app))] * 700
        hosts = self.run_scheduler(app, *turns, app.sched.die)
        self.assertEqual([], again)
        self.assertEqual({(1, True)}, {
            (h.current_notification_number, h.last_notification > 0) for h in hosts.values()})

    def test_results_for_a_configuration_that_was_given_back(self):
        """A spare scheduler that waits, maybe for days"""
        app = self.create('scheduler-master')
        app.sched.waiting_results = [mock.Mock()]
        with mock.patch.object(app, 'handleRequests') as handle_requests:
            handle_requests.side_effect = lambda timeout: (
                self.put_conf(app, 'scheduler-master') or (0, [], 0))
            with mock.patch.object(app.sched, 'run'):
                app.do_loop_turn()
        self.assertEqual([], app.sched.waiting_results)

    def test_signal_during_the_load_of_the_scheduler(self):
        """load_conf() prepares the scheduler to run: the signal must not be lost"""
        app = self.create('scheduler-master')
        self.put_conf(app, 'scheduler-master')
        with mock.patch.object(app.sched, 'run') as run, \
                mock.patch.object(MacroResolver, 'init', side_effect=lambda conf:
                                  app.manage_signal(signal.SIGTERM, None)):
            app.do_loop_turn()
        self.assertTrue(app.interrupted)
        run.assert_not_called()

    def test_satellite_that_stops(self):
        """All its processes may have got the signal: none of them is restarted"""
        app = self.create('poller-1')
        self.put_conf(app, 'poller-1')
        app.setup_new_conf()
        app.modules_manager = mock.Mock()
        app.returns_queue = mock.Mock(empty=lambda: True)
        app.timeout = 0
        app.interrupted = True
        names = ('create_and_launch_worker', 'get_new_actions', 'manage_returns')
        with mock.patch.multiple(app, **dict.fromkeys(names, mock.DEFAULT)) as calls:
            app.do_loop_turn()
        self.assertEqual([0, 0, 1], [calls[name].call_count for name in names])
        app.check_and_del_zombie_modules()
        self.assertEqual([], app.modules_manager.method_calls)
        with self.assertRaises(bottle.HTTPError) as error:
            app.scheduler_interface.push_actions([], 0)
        self.assertEqual(503, error.exception.status_code)

    def test_spare_arbiter(self):
        app = Arbiter([''], False, False, False, False, None)
        magic_hash = str(self.arbiter_conf.magic_hash)
        self.assertFalse(app.interface.have_conf(magic_hash))
        # What the load of its own files gives
        app.me, app.host, app.port = self.link('arbiter-spare'), 'arbiter-spare', 7770
        app.interface.put_conf(self.daemons['arbiter-spare'].confs[0])
        # It is not loaded yet, but the master must not send it again
        self.assertTrue(app.interface.have_conf(magic_hash))
        app.setup_new_conf()
        self.assertTrue(app.interface.have_conf(magic_hash))
        self.assertFalse(app.interface.have_conf('0'))
        self.assertEqual('arbiter-spare', app.me.get_name())


if __name__ == '__main__':
    unittest.main()
