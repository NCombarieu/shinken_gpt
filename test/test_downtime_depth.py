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

"""scheduled_downtime_depth is the number of downtimes in effect.

Cancelling a downtime that was not in effect used to decrement the depth: the
next cancelled downtime then left the object "in downtime" for ever, without
any notification.
"""

import pickle
import random

from shinken_test import *


class TestDowntimeDepth(ShinkenTest):

    def setUp(self):
        super().setUp()
        self.host = self.sched.hosts.find_by_name("test_host_0")
        self.router = self.sched.hosts.find_by_name("test_router_0")
        self.svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        for item in (self.host, self.router, self.svc):
            item.checks_in_progress = []
            item.act_depend_of = []

    def _cmd(self, line, *args):
        self.sched.run_external_command(('[%d] ' % time.time()) + line % args)

    def _schedule(self, item, start, duration=600, trigger_id=0, fixed=1):
        """Schedule a downtime that starts in ``start`` seconds and return it."""
        now = int(time.time())
        name = ('SVC_DOWNTIME;test_host_0;test_ok_0' if item is self.svc
                else 'HOST_DOWNTIME;%s' % item.get_name())
        self._cmd('SCHEDULE_%s;%d;%d;%d;%d;%d;admin;work', name, now + start,
                  now + start + duration, fixed, trigger_id, duration)
        return item.downtimes[-1]

    def _delete(self, dt):
        self._cmd('DEL_%s_DOWNTIME;%d', 'SVC' if dt.ref is self.svc else 'HOST', dt.id)

    def _loop(self):
        self.sched.update_downtimes_and_comments()

    def _assert_depth(self, item, depth):
        self.assertEqual(depth, len([d for d in item.downtimes if d.is_in_effect]))
        self.assertEqual(depth, item.scheduled_downtime_depth)
        self.assertEqual(depth > 0, item.in_scheduled_downtime)

    def _last_update(self, item, broks):
        """What Livestatus gets"""
        brok = [b for b in broks if b.type == 'update_%s_status' % item.my_type][-1]
        brok.prepare()
        return brok.data

    def test_future_then_active_downtime_cancelled(self):
        for item in (self.svc, self.host):
            self._delete(self._schedule(item, 3600))
            self._loop()
            self._assert_depth(item, 0)
            # No downtime ever began: nothing to tell to the contacts
            self.assert_no_log_match('CANCELLED')
            self.assertEqual({}, item.notifications_in_progress)

            dt = self._schedule(item, 0)
            self._loop()
            self._assert_depth(item, 1)
            self._delete(dt)
            self._loop()
            self._assert_depth(item, 0)
            self.assert_any_log_match('DOWNTIME ALERT.*;CANCELLED')
            self.assertEqual([], item.downtimes)
            self.clear_logs()

        # And the object is notified again
        self.scheduler_loop(3, [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']])
        self.assertEqual('HARD', self.svc.state_type)
        self.assert_any_log_match('SERVICE NOTIFICATION.*;CRITICAL;')

    def test_future_downtime_cancelled_during_another_one(self):
        self._schedule(self.svc, 0)
        self._loop()
        self._delete(self._schedule(self.svc, 3600))
        self._loop()
        self._assert_depth(self.svc, 1)
        self.scheduler_loop(3, [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']])
        self.assert_no_log_match('SERVICE NOTIFICATION.*;CRITICAL;')

    def test_delete_all_downtimes(self):
        for item, name in ((self.host, 'HOST_DOWNTIMES;test_host_0'),
                           (self.svc, 'SVC_DOWNTIMES;test_host_0;test_ok_0')):
            self._schedule(item, 0)
            for i in range(3):
                self._schedule(item, 3600 + i)
            self._loop()
            self._assert_depth(item, 1)
            self._cmd('DEL_ALL_' + name)
            self._loop()
            self._assert_depth(item, 0)
            self.assertEqual([], item.downtimes)

    def test_downtime_deleted_twice(self):
        first, second = self._schedule(self.svc, 0), self._schedule(self.svc, 0)
        self._loop()
        self._assert_depth(self.svc, 2)
        self._delete(first)
        self._delete(first)
        self._loop()
        self._assert_depth(self.svc, 1)
        self.assertEqual([second], self.svc.downtimes)

    def test_triggered_downtime_deleted_before_its_trigger(self):
        """The trigger still knows the deleted downtime: it must not start it"""
        trigger = self._schedule(self.router, 100)
        triggered = self._schedule(self.host, 100, trigger_id=trigger.id)
        self._delete(triggered)
        self._loop()
        time.sleep(101)
        self._loop()
        self._assert_depth(self.router, 1)
        self._assert_depth(self.host, 0)

    def test_untriggered_flexible_downtime_ends_silently(self):
        self.scheduler_loop(3, [[self.host, 0, 'UP'], [self.svc, 0, 'OK']])
        self._schedule(self.svc, 0, fixed=0)
        time.sleep(601)
        self._loop()
        self.assertEqual([], self.svc.downtimes)
        self.assertFalse(self.svc.in_scheduled_downtime_during_last_check)
        self.assert_no_log_match('DOWNTIME ALERT')

    def test_flexible_downtime_of_a_known_problem(self):
        """The problem is older than the downtime, or than its first possible date"""
        self.scheduler_loop(3, [[self.host, 2, 'DOWN'], [self.svc, 2, 'CRITICAL']])
        for start in (0, 300):
            for item in (self.host, self.svc):
                self.assertEqual('HARD', item.state_type)
                self.clear_logs()
                dt = self._schedule(item, start, fixed=0)
                self._loop()
                self._assert_depth(item, 1 if start == 0 else 0)
                time.sleep(start)
                self._loop()
                self._assert_depth(item, 1)
                self.assert_any_log_match('DOWNTIME ALERT.*;STARTED')
                self.assertAlmostEqual(time.time() + dt.duration, dt.real_end_time, delta=5)
                time.sleep(dt.duration + 1)
                self._loop()
                self._assert_depth(item, 0)
                self.assertEqual([], item.downtimes)

    def test_flexible_downtime_of_a_soft_problem(self):
        """It starts with the HARD state, like the notifications"""
        self.svc.max_check_attempts = 3
        self.scheduler_loop(1, [[self.host, 0, 'UP'], [self.svc, 2, 'CRITICAL']])
        self.assertEqual('SOFT', self.svc.state_type)
        self._schedule(self.svc, 0, fixed=0)
        self._loop()
        self._assert_depth(self.svc, 0)
        self.scheduler_loop(2, [[self.svc, 2, 'CRITICAL']])
        self._assert_depth(self.svc, 1)
        self.assert_no_log_match('SERVICE NOTIFICATION.*;CRITICAL;')

    def test_flexible_downtime_of_an_impact(self):
        """Only the host has a problem: its service shows UNKNOWN, but its last check was good"""
        self.svc.act_depend_of = [(self.host, ['d', 'u', 's', 'f'], 'logic_dep', None, True)]
        self.scheduler_loop(1, [[self.host, 0, 'UP'], [self.svc, 0, 'OK']])
        self.scheduler_loop(3, [[self.host, 2, 'DOWN']])
        self.assertEqual(('UNKNOWN', 'HARD', True),
                         (self.svc.state, self.svc.state_type, self.svc.is_impact))
        self._schedule(self.svc, 0, fixed=0)
        self._loop()
        self._assert_depth(self.svc, 0)

    def test_downtime_added_after_the_start_of_its_trigger(self):
        trigger = self._schedule(self.router, 0)
        self._loop()
        for item in (self.host, self.svc):
            del self.sched.broks[:], item.broks[:]
            dt = self._schedule(item, 0, duration=300, trigger_id=trigger.id, fixed=0)
            self._assert_depth(item, 1)
            self.assertAlmostEqual(time.time() + 300, dt.real_end_time, delta=5)
            self.assertTrue(self._last_update(item, self.sched.broks)['in_scheduled_downtime'])
        # The whole period of this one is over: it does not start
        self._schedule(self.router, -100, duration=50, trigger_id=trigger.id, fixed=0)
        self._loop()
        self._assert_depth(self.router, 1)
        self.assertEqual([trigger], self.router.downtimes)

    def test_livestatus_sees_the_triggered_downtime(self):
        trigger = self._schedule(self.router, 100)
        for item in (self.host, self.svc):
            self._schedule(item, 100, trigger_id=trigger.id)
        time.sleep(100)
        for item in (self.host, self.svc):
            del item.broks[:]
        self._loop()
        for item in (self.host, self.svc):
            self._assert_depth(item, 1)
            self.assertTrue(self._last_update(item, item.broks)['in_scheduled_downtime'])

    def test_brok_of_a_downtime(self):
        dt = self._schedule(self.host, 100)
        brok = dt.get_initial_status_brok()
        brok.prepare()
        self.assertEqual('downtime_raise', brok.type)
        self.assertEqual(
            {'id': dt.id, 'entry_time': dt.entry_time, 'fixed': True, 'duration': 600,
             'start_time': dt.start_time, 'end_time': dt.end_time, 'author': 'admin'}, brok.data)

    def test_unknown_trigger(self):
        self._schedule(self.host, 0, trigger_id=42)
        self.assert_any_log_match(
            "The downtime of host 'test_host_0' by admin will never start: the downtime 42 that "
            "should trigger it does not exist here")
        self._loop()
        self._assert_depth(self.host, 0)

    def test_random_sequences(self):
        """Whatever the order, the depth is the number of downtimes in effect"""
        rnd = random.Random(42)
        items = (self.svc, self.host, self.router)
        for step in range(300):
            action = rnd.randrange(4)
            existing = list(self.sched.downtimes.values())
            if action <= 1:
                trigger = rnd.choice(existing).id if existing and rnd.randrange(3) == 0 else 0
                self._schedule(rnd.choice(items), rnd.choice((-50, 0, 40, 200)),
                               rnd.choice((60, 300)), trigger)
            elif action == 2 and existing:
                self._delete(rnd.choice(existing))
            else:
                time.sleep(rnd.randrange(30))
            if rnd.randrange(2):
                self._loop()
                for item in items:
                    self._assert_depth(item, len([d for d in item.downtimes if d.is_in_effect]))
        time.sleep(1000)
        self._loop()
        self._loop()
        for item in items:
            self._assert_depth(item, 0)
            self.assertEqual([], item.downtimes)

    def test_corrupted_retention_is_healed(self):
        """States saved by a scheduler that had this bug"""
        active = self._schedule(self.host, 0)
        self._loop()
        self.host.scheduled_downtime_depth = -2
        self.host.in_scheduled_downtime = False
        self.svc.scheduled_downtime_depth = -3
        self.svc.in_scheduled_downtime = True
        data = self.sched.get_retention_data()
        # Older versions saved the two attributes
        for d, item in ((data['hosts']['test_host_0'], self.host),
                        (data['services'][('test_host_0', 'test_ok_0')], self.svc)):
            d['scheduled_downtime_depth'] = item.scheduled_downtime_depth
            d['in_scheduled_downtime'] = item.in_scheduled_downtime
        blob = pickle.dumps(data)

        self.setUp()
        self.sched.restore_retention_data(pickle.loads(blob))
        self._loop()
        self.assertEqual([active.id], [d.id for d in self.host.downtimes])
        self._assert_depth(self.host, 1)
        self._assert_depth(self.svc, 0)
        self._delete(self.host.downtimes[0])
        self._loop()
        self._assert_depth(self.host, 0)

    def test_restored_trigger_whose_triggered_host_is_gone(self):
        trigger = self._schedule(self.host, 100)
        self._schedule(self.svc, 100, trigger_id=trigger.id)
        self._schedule(self.router, 100, trigger_id=trigger.id)
        data = self.sched.get_retention_data()
        del data['hosts']['test_router_0']
        blob = pickle.dumps(data)

        self.setUp()
        self.sched.restore_retention_data(pickle.loads(blob))
        time.sleep(101)
        self._loop()
        self._assert_depth(self.host, 1)
        self._assert_depth(self.svc, 1)
        self._assert_depth(self.router, 0)

    def test_cancelled_contact_downtime_does_not_start_again(self):
        contact = self.sched.contacts.find_by_name('test_contact')
        now = int(time.time())
        self._cmd('SCHEDULE_CONTACT_DOWNTIME;test_contact;%d;%d;admin;holidays', now, now + 600)
        self._loop()
        dt = contact.downtimes[0]
        self.assertTrue(dt.is_in_effect)
        self.clear_logs()
        self._cmd('DEL_CONTACT_DOWNTIME;%d', dt.id)
        self._loop()
        self.assertFalse(dt.is_in_effect)
        self.assertEqual([], contact.downtimes)
        self.assertEqual({}, self.sched.contact_downtimes)
        self.assert_no_log_match('CONTACT DOWNTIME ALERT.*;STARTED')

    def test_contact_downtime_in_the_past_is_removed(self):
        contact = self.sched.contacts.find_by_name('test_contact')
        now = int(time.time())
        self._cmd('SCHEDULE_CONTACT_DOWNTIME;test_contact;%d;%d;admin;x', now - 600, now - 300)
        self._loop()
        self.assertEqual([], contact.downtimes)
        self.assertEqual({}, self.sched.contact_downtimes)


if __name__ == '__main__':
    unittest.main()
