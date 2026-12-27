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

"""Round trip of the scheduler retention data.

The data built by ``Scheduler.get_retention_data()`` is pickled, loaded back
and given to ``Scheduler.restore_retention_data()`` on a freshly configured
scheduler. Downtimes, acknowledgements and comments must be effective after
the restoration (no notification during a restored downtime).
"""

import pickle
from unittest import mock

from shinken_test import *
from shinken.action import Action
from shinken.comment import Comment
from shinken.notification import Notification
from shinken.property import BoolProp


class TestRetentionRoundTrip(ShinkenTest):

    def _objects(self):
        host = self.sched.hosts.find_by_name("test_host_0")
        host.checks_in_progress = []
        host.act_depend_of = []
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        svc.checks_in_progress = []
        svc.act_depend_of = []
        return host, svc

    def test_downtime_ack_comment_survive_restart(self):
        host, svc = self._objects()
        now = time.time()

        # Host in a fixed downtime for 10 minutes
        self.sched.run_external_command(
            "[%d] SCHEDULE_HOST_DOWNTIME;test_host_0;%d;%d;1;0;600;admin;maintenance"
            % (now, now, now + 600))
        # Service in a HARD CRITICAL state, then acknowledged
        self.scheduler_loop(3, [[host, 0, 'UP'], [svc, 2, 'CRITICAL']])
        self.sched.run_external_command(
            "[%d] ACKNOWLEDGE_SVC_PROBLEM;test_host_0;test_ok_0;2;1;1;admin;working on it"
            % now)
        # And a plain comment on the service
        self.sched.run_external_command(
            "[%d] ADD_SVC_COMMENT;test_host_0;test_ok_0;1;admin;some comment" % now)
        self.scheduler_loop(1, [])

        self.assertEqual(1, host.scheduled_downtime_depth)
        self.assertTrue(svc.problem_has_been_acknowledged)

        blob = pickle.dumps(self.sched.get_retention_data(), pickle.HIGHEST_PROTOCOL)

        # "Restart": a brand new scheduler with the same configuration
        self.setUp()
        host, svc = self._objects()
        self.assertEqual(0, host.scheduled_downtime_depth)
        self.assertFalse(svc.problem_has_been_acknowledged)

        self.sched.restore_retention_data(pickle.loads(blob))

        # Downtime is effective
        self.assertEqual(1, len(host.downtimes))
        self.assertIn(host.downtimes[0], list(self.sched.downtimes.values()))
        self.assertEqual(1, host.scheduled_downtime_depth)
        self.assertTrue(host.in_scheduled_downtime)
        # Acknowledgement is effective
        self.assertIsNotNone(svc.acknowledgement)
        self.assertIs(svc, svc.acknowledgement.ref)
        self.assertTrue(svc.problem_has_been_acknowledged)
        self.assertEqual('CRITICAL', svc.state)
        self.assertEqual('HARD', svc.state_type)
        # Comments are re-attached and registered in the scheduler
        texts = [c.comment for c in svc.comments]
        self.assertIn('some comment', texts)
        for c in svc.comments:
            self.assertIs(svc, c.ref)
            self.assertIn(c, list(self.sched.comments.values()))
        # New objects do not reuse restored ids
        from shinken.downtime import Downtime
        self.assertGreater(Downtime.id, host.downtimes[0].id)

        # The host goes HARD DOWN during the restored downtime: no
        # notification must be raised
        self.clear_logs()
        self.clear_actions()
        self.scheduler_loop(3, [[host, 2, 'DOWN']])
        self.assertEqual('HARD', host.state_type)
        self.assert_no_log_match('HOST NOTIFICATION')

    def test_broks_of_the_restored_comments(self):
        """A broker that already works must not show a moment without acknowledgement"""
        now = int(time.time())
        host, svc = self._objects()
        self.scheduler_loop(3, [[host, 0, 'UP'], [svc, 2, 'CRITICAL']])
        self.sched.run_external_command(
            '[%d] ACKNOWLEDGE_SVC_PROBLEM;test_host_0;test_ok_0;2;1;1;admin;x' % now)
        self.sched.run_external_command(
            '[%d] SCHEDULE_HOST_DOWNTIME;test_host_0;%d;%d;1;0;0;admin;x' % (now, now, now + 600))
        self.sched.update_downtimes_and_comments()
        blob = pickle.dumps(self.sched.get_retention_data())
        self.setUp()
        self.sched.brokers.clear()
        del self.sched.broks[:]
        self.sched.restore_retention_data(pickle.loads(blob))
        broks = {}
        for brok in self.sched.broks:
            broks.setdefault(brok.type, []).append(pickle.loads(pickle.dumps(brok)))
        for brok in broks['update_service_status'] + broks['update_host_status']:
            brok.prepare()
        self.assertEqual({True}, {brok.data['problem_has_been_acknowledged']
                                  for brok in broks['update_service_status']})
        self.assertEqual({1}, {brok.data['scheduled_downtime_depth']
                               for brok in broks['update_host_status']})

    def restored_checks(self, next_chk, period=None):
        """Return the dates of the next checks after a restart, with these dates in the file"""
        objects = self._objects()
        for o in objects:
            o.next_chk = o.next_maintenance_chk = int(next_chk)
        blob = pickle.dumps(self.sched.get_retention_data())
        self.setUp()
        objects = self._objects()
        for o in objects:
            o.check_period = o.maintenance_check_period = period or o.check_period
            o.maintenance_check_command = o.check_command
            o.maintenance_checks_enabled = True
        self.sched.restore_retention_data(pickle.loads(blob))
        self.sched.schedule()
        return [date for o in objects for date in (o.next_chk, o.next_maintenance_chk)]

    def test_checks_planned_by_a_clock_that_was_ahead(self):
        """Another machine, or this one before its clock was right, saved the states"""
        now = int(time.time())
        for ahead in 7200, 30 * 86400:
            for date in self.restored_checks(now + ahead):
                self.assertLess(date, now + 310)
        for ahead in 20, 40:
            self.assertEqual({now + ahead}, set(self.restored_checks(now + ahead)))

    def test_checks_after_the_end_of_a_closed_period(self):
        """The next check is not too far if the period has no time before it"""
        opening = int(time.time()) // 86400 * 86400 + 3 * 86400
        period = mock.Mock(get_next_valid_time_from_t=lambda t: max(int(t), opening))
        self.assertEqual({opening}, set(self.restored_checks(opening, period)))
        self.assertEqual({opening}, set(self.restored_checks(opening + 7200, period)))

    def test_restore_unknown_objects_is_ignored(self):
        host, svc = self._objects()
        data = {'hosts': {'no_such_host': {}},
                'services': {('no_such_host', 'nope'): {}}}
        self.sched.restore_retention_data(data)
        self.assertEqual(0, host.scheduled_downtime_depth)

    def _restart(self, old_version=False):
        """Restart the scheduler with its retention, but without unmodified checks"""
        data = self.sched.get_retention_data()
        if old_version:
            # All the switches of the hosts were saved
            for h in self.sched.hosts:
                for prop, entry in h.__class__.properties.items():
                    if entry.retention and isinstance(entry, BoolProp):
                        data['hosts'][h.get_name()].setdefault(prop, getattr(h, prop))
        blob = pickle.dumps(data)
        self.setUp()
        host, svc = self._objects()
        for item in (host, svc):
            for prop, entry in item.__class__.properties.items():
                if entry.retention and isinstance(entry, BoolProp):
                    setattr(item, prop, 'conf')
        self.sched.restore_retention_data(pickle.loads(blob))
        return host, svc

    # For the other properties, see test_retention_changes.py
    def test_configuration_wins_if_not_modified(self):
        for old_version in (False, True):
            for item in self._restart(old_version):
                for prop, entry in item.__class__.properties.items():
                    if entry.retention and isinstance(entry, BoolProp):
                        self.assertEqual('conf', getattr(item, prop), prop)

    def test_modified_properties_are_kept(self):
        for old_version in (False, True):
            self.setUp()
            for line in ('DISABLE_HOST_CHECK;test_host_0', 'START_OBSESSING_OVER_HOST;test_host_0',
                         'DISABLE_SVC_CHECK;test_host_0;test_ok_0',
                         'DISABLE_HOST_EVENT_HANDLER;test_host_0',
                         'DISABLE_SVC_EVENT_HANDLER;test_host_0;test_ok_0',
                         'STOP_OBSESSING_OVER_SVC;test_host_0;test_ok_0'):
                self.sched.run_external_command('[%d] %s' % (time.time(), line))
            host, svc = self._restart(old_version)
            self.assertIs(False, host.active_checks_enabled)
            # Like for the services
            self.assertIs(False, host.event_handler_enabled)
            self.assertIs(False, svc.event_handler_enabled)
            self.assertIs(True, host.obsess_over_host)
            self.assertIs(False, svc.active_checks_enabled)
            self.assertIs(False, svc.obsess_over_service)
            # The other ones were not modified
            for item in (host, svc):
                for prop in ('passive_checks_enabled', 'notifications_enabled',
                             'process_perf_data', 'flap_detection_enabled'):
                    self.assertEqual('conf', getattr(item, prop), prop)

    def test_comment_of_a_restored_downtime(self):
        """The automatic comment goes away with its downtime"""
        now = int(time.time())
        for name in ('HOST_DOWNTIME;test_host_0', 'SVC_DOWNTIME;test_host_0;test_ok_0'):
            # One that ends and one that is cancelled
            for start in (now, now + 10000):
                self.sched.run_external_command('[%d] SCHEDULE_%s;%d;%d;1;0;0;admin;x' % (
                    now, name, start, start + 600))
        self.sched.run_external_command('[%d] ADD_HOST_COMMENT;test_host_0;1;admin;y' % now)
        self.sched.update_downtimes_and_comments()
        host, svc = self._restart()
        self.sched.update_downtimes_and_comments()
        self.assertEqual([3, 2], [len(host.comments), len(svc.comments)])
        time.sleep(601)
        self.sched.update_downtimes_and_comments()
        self.assertEqual([2, 1], [len(host.comments), len(svc.comments)])
        for item, name in ((host, 'HOST'), (svc, 'SVC')):
            self.sched.run_external_command('[%d] DEL_%s_DOWNTIME;%d' % (
                now, name, item.downtimes[0].id))
        self.sched.update_downtimes_and_comments()
        self.assertEqual(['y'], [c.comment for c in host.comments])
        self.assertEqual([], svc.comments)
        self.assertEqual(['y'], [c.comment for c in self.sched.comments.values()])

    def test_comments_left_by_an_older_version(self):
        host, svc = self._objects()
        now = int(time.time())
        self.sched.run_external_command(
            '[%d] SCHEDULE_HOST_DOWNTIME;test_host_0;%d;%d;1;0;0;admin;x' % (now, now, now + 600))
        # Not known: do not delete the comment of the downtime that is still there
        del host.downtimes[0].comment_id
        host, svc = self._restart()
        self.sched.update_downtimes_and_comments()
        self.assertEqual(1, len(host.comments))
        time.sleep(601)
        self.sched.update_downtimes_and_comments()
        self.assertEqual(([], 1), (host.downtimes, len(host.comments)))
        # No more downtime, at the next restart
        host, svc = self._restart()
        self.sched.update_downtimes_and_comments()
        self.assertEqual([], host.comments)
        self.assertEqual({}, self.sched.comments)

    def test_numbers_of_another_scheduler(self):
        """An object that comes from another scheduler: its numbers are maybe already used"""
        host, svc = self._objects()
        now = int(time.time())
        self.scheduler_loop(3, [[host, 2, 'DOWN'], [svc, 2, 'CRITICAL']])
        for name in ('HOST_DOWNTIME;test_host_0', 'SVC_DOWNTIME;test_host_0;test_ok_0'):
            self.sched.run_external_command('[%d] SCHEDULE_%s;%d;%d;1;0;0;admin;x' % (
                now, name, now, now + 600))
        self.sched.update_downtimes_and_comments()
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data()))
        first = Action.id + 1000
        for item in (data['hosts']['test_host_0'], data['services'][('test_host_0', 'test_ok_0')]):
            notifications = list(item['notifications_in_progress'].values())
            self.assertGreater(len(notifications), 0)
            for number, notification in enumerate(notifications, first):
                notification.id = number
            item['notifications_in_progress'] = {n.id: n for n in notifications}
            comment, = item['comments']
            comment.id = item['downtimes'][0].comment_id = 5

        self.setUp()
        # A second module that has the same states of an object changes nothing
        again = {'hosts': pickle.loads(pickle.dumps(data['hosts']))}
        self.sched.restore_retention_data(data)
        self.sched.restore_retention_data(again)
        host, svc = self._objects()
        notifications = {}
        for item in (host, svc):
            for number, notification in item.notifications_in_progress.items():
                self.assertIs(item, notification.ref)
                self.assertEqual(number, notification.id)
                self.assertIs(notification, self.sched.actions[number])
                notifications[number] = notification
            comment, = item.comments
            self.assertIs(comment, self.sched.comments[comment.id])
            self.assertEqual(comment.id, item.downtimes[0].comment_id)
        self.assertEqual(notifications, self.sched.actions)
        self.assertEqual(len(host.notifications_in_progress) + len(svc.notifications_in_progress),
                         len(notifications))
        self.assertIn(first, host.notifications_in_progress)
        # The next ones have other numbers
        self.assertNotIn(Notification(ref=host).id, notifications)
        host.add_comment(Comment(host, True, 'admin', 'y', 1, 1, 0, False, 0))
        self.assertEqual(3, len({c.id for item in (host, svc) for c in item.comments}))
        # The end of a downtime only removes its own comment
        self.sched.run_external_command('[%d] DEL_SVC_DOWNTIME;%d' % (now, svc.downtimes[0].id))
        self.sched.update_downtimes_and_comments()
        self.assertEqual([2, 0], [len(host.comments), len(svc.comments)])


if __name__ == '__main__':
    unittest.main()
