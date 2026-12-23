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

"""Nagios external commands that were accepted and did nothing."""

from shinken_test import *


class NagiosCommandsTest(ShinkenTest):

    def _cmd(self, line):
        self.sched.run_external_command('[%d] %s' % (time.time(), line))
        self.assert_no_log_match('ERROR|WARNING')

    def _status_broks(self):
        broks = [b for b in self.sched.broks if b.type.startswith('update_')]
        self.sched.broks = []
        for b in broks:
            b.prepare()
        return broks


class TestCommandsOnChilds(NagiosCommandsTest):
    """router0 and router1 -> host0 and host1, and host1 is also behind host0"""

    def setUp(self):
        self.setup_with_file('etc/shinken_problem_impact.cfg')
        hosts = self.sched.hosts
        self.router = hosts.find_by_name('test_router_0')
        self.other_router = hosts.find_by_name('test_router_1')
        self.childs = [hosts.find_by_name('test_host_0'), hosts.find_by_name('test_host_1')]
        self.router.childs = [self.childs[0]]
        self.childs[0].childs = [self.childs[1]]
        self.childs[1].childs = []

    def _disabled(self):
        return sorted(i.get_full_name() for i in self.sched.iter_hosts_and_services()
                      if not i.notifications_enabled)

    def test_host_and_child_notifications(self):
        self._cmd('DISABLE_HOST_AND_CHILD_NOTIFICATIONS;test_router_0')
        self.assertEqual(['test_host_0', 'test_host_1', 'test_router_0'], self._disabled())
        self.assertEqual(1, self.childs[1].modified_attributes)
        self.assertEqual(3, len(self._status_broks()))
        self._cmd('ENABLE_HOST_AND_CHILD_NOTIFICATIONS;test_host_0')
        self.assertEqual(['test_router_0'], self._disabled())

    def test_all_notifications_beyond_host(self):
        self._cmd('DISABLE_ALL_NOTIFICATIONS_BEYOND_HOST;test_router_0')
        services = ['%s/test_ok_%d' % (h, i) for h in ('test_host_0', 'test_host_1')
                    for i in (0, 1)]
        self.assertEqual(sorted(['test_host_0', 'test_host_1'] + services), self._disabled())
        self._cmd('ENABLE_ALL_NOTIFICATIONS_BEYOND_HOST;test_router_0')
        self.assertEqual([], self._disabled())

    def test_loop_in_the_childs(self):
        self.childs[1].childs = [self.router]
        self._cmd('DISABLE_HOST_AND_CHILD_NOTIFICATIONS;test_router_0')
        self.assertEqual(['test_host_0', 'test_host_1', 'test_router_0'], self._disabled())

    def test_propagated_downtime(self):
        now = int(time.time())
        self._cmd('SCHEDULE_AND_PROPAGATE_HOST_DOWNTIME;test_router_0;%d;%d;1;0;0;admin;work'
                  % (now, now + 600))
        self.sched.update_downtimes_and_comments()
        for h in [self.router] + self.childs:
            self.assertEqual(1, len(h.downtimes))
            self.assertEqual((0, True, 'admin', 'work', now, now + 600),
                             (h.downtimes[0].trigger_id, h.downtimes[0].is_in_effect,
                              h.downtimes[0].author, h.downtimes[0].comment,
                              h.downtimes[0].start_time, h.downtimes[0].end_time))
            self.assertEqual(1, h.scheduled_downtime_depth)
        self.assertEqual([], self.other_router.downtimes)
        time.sleep(601)
        self.sched.update_downtimes_and_comments()
        for h in [self.router] + self.childs:
            self.assertEqual(0, h.scheduled_downtime_depth)

    def test_propagated_triggered_downtime(self):
        """A flexible downtime of the parent starts the ones of its childs"""
        now = int(time.time())
        self._cmd('SCHEDULE_AND_PROPAGATE_TRIGGERED_HOST_DOWNTIME;test_router_0;%d;%d;0;0;300;'
                  'admin;work' % (now, now + 600))
        self.sched.update_downtimes_and_comments()
        parent = self.router.downtimes[0]
        self.assertEqual(0, parent.trigger_id)
        for h in self.childs:
            self.assertEqual([parent.id], [dt.trigger_id for dt in h.downtimes])
            self.assertEqual(0, h.scheduled_downtime_depth)
        self.router.act_depend_of = []
        self.router.checks_in_progress = []
        self.scheduler_loop(6, [[self.router, 2, 'DOWN']], verbose=False)
        for h in [self.router] + self.childs:
            self.assertEqual(1, h.scheduled_downtime_depth, h.get_name())
        self._cmd('DEL_HOST_DOWNTIME;%d' % parent.id)
        self.sched.update_downtimes_and_comments()
        for h in [self.router] + self.childs:
            self.assertEqual(0, h.scheduled_downtime_depth)
            self.assertEqual([], h.downtimes)


class TestOtherCommands(NagiosCommandsTest):

    def setUp(self):
        super().setUp()
        self.host = self.sched.hosts.find_by_name('test_host_0')
        self.svc = self.sched.services.find_srv_by_name_and_hostname('test_host_0', 'test_ok_0')
        for item in (self.host, self.svc):
            item.checks_in_progress = []
            item.act_depend_of = []

    def test_notification_number(self):
        for item, line in ((self.host, 'HOST_NOTIFICATION_NUMBER;test_host_0;'),
                           (self.svc, 'SVC_NOTIFICATION_NUMBER;test_host_0;test_ok_0;')):
            state = [[self.host, 2, 'DOWN']] if item is self.host else \
                [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']]
            self.scheduler_loop(3, state, verbose=False)
            self.assertEqual(1, item.current_notification_number)
            self._status_broks()
            self.clear_logs()
            self._cmd('SET_%s5' % line)
            self.assertEqual(5, item.current_notification_number)
            self.assertEqual(5, self._status_broks()[0].data['current_notification_number'])
            # The next notification is the sixth one
            time.sleep(item.notification_interval * item.interval_length + 1)
            self.scheduler_loop(1, state, verbose=False)
            self.assertEqual(6, item.current_notification_number)
            self.sched.run_external_command('[1] SET_%s-1' % line)
            self.assertEqual(6, item.current_notification_number)
            self.clear_logs()

    def test_delay_notification(self):
        for item, name, state in (
                (self.svc, 'SVC_NOTIFICATION;test_host_0;test_ok_0',
                 [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']]),
                (self.host, 'HOST_NOTIFICATION;test_host_0', [[self.host, 2, 'DOWN']])):
            delay = item.first_notification_delay
            self.scheduler_loop(3, state, verbose=False)
            self.assertEqual(1, item.current_notification_number)
            interval = item.notification_interval * item.interval_length
            self._cmd('DELAY_%s;%d' % (name, time.time() + interval + 600))
            self.assertEqual(delay, item.first_notification_delay)
            time.sleep(interval + 300)
            self.scheduler_loop(1, state, verbose=False)
            self.assertEqual(1, item.current_notification_number)
            time.sleep(301)
            self.scheduler_loop(1, state, verbose=False)
            self.assertEqual(2, item.current_notification_number)
            # Never sooner than planned, and not in the past
            master = [n for n in item.notifications_in_progress.values() if not n.contact][0]
            before = master.t_to_go
            self._cmd('DELAY_%s;%d' % (name, time.time() + 10))
            self.assertEqual(before, master.t_to_go)
            self.sched.run_external_command('[1] DELAY_%s;%d' % (name, time.time() - 10))
            self.assert_any_log_match('WARNING.*cannot be delayed')
            self.assertEqual(before, master.t_to_go)
            self.clear_logs()

    def test_global_event_handler(self):
        self.svc.event_handler = self.host.event_handler = None
        self.svc.event_handler_enabled = self.host.event_handler_enabled = True
        self.scheduler_loop(1, [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']], verbose=False)
        self.assert_no_log_match('EVENT HANDLER')
        self._cmd('CHANGE_GLOBAL_HOST_EVENT_HANDLER;eventhandler')
        self._cmd('CHANGE_GLOBAL_SVC_EVENT_HANDLER;eventhandler')
        self.assertEqual(256, self.sched.conf.modified_attributes)
        self.assertEqual(2, len([b for b in self._status_broks()
                                 if b.type == 'update_program_status']))
        self.scheduler_loop(1, [[self.svc, 0, 'OK']], verbose=False)
        self.assert_any_log_match('SERVICE EVENT HANDLER: test_host_0;test_ok_0;OK;.*eventhandler')
        self.scheduler_loop(1, [[self.host, 2, 'DOWN']], verbose=False)
        self.assert_any_log_match('HOST EVENT HANDLER: test_host_0;DOWN;.*eventhandler')

    def test_save_state_information(self):
        saved = []
        self.sched.conf.retention_update_interval = 0
        self.sched.hook_point = saved.append
        self._cmd('SAVE_STATE_INFORMATION')
        self.assertEqual(['save_retention'], saved)

    def test_unsupported_commands(self):
        for line in ('PROCESS_FILE;/tmp/file;0', 'SHUTDOWN_PROGRAM', 'READ_STATE_INFORMATION'):
            for mgr in (self.external_command_dispatcher, self.sched.external_command):
                self.clear_logs()
                self.broks = []
                mgr.resolve_command(ExternalCommand('[1] ' + line))
                self.assert_any_log_match("WARNING.*%s' is not supported" % line)


if __name__ == '__main__':
    unittest.main()
