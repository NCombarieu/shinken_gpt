#!/usr/bin/env python

# What the brokers show is the last brok that they receive. Some wait in the host or in the
# service until the end of the turn, others go at once to the queue: an older copy of the state
# must never come after a newer one.

import time

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = contacts('ann') + """
define host{
    use                     gen-host
    host_name               h
    check_interval          5
    contacts                ann
}
define service{
    use                     gen-service
    host_name               h
    service_description     s
    contacts                ann
}
"""


class TestStatusBroksOrder(ConfFromText):

    def setUp(self):
        self.load(OBJECTS)
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h')
        self.service = self.sched.services.find_srv_by_name_and_hostname('h', 's')
        self.items = (('HOST', 'h', self.host), ('SVC', 'h;s', self.service))
        self.scheduler_loop(2, [[self.host, 2, 'DOWN'], [self.service, 2, 'CRITICAL']])
        self.assertEqual(['HARD', 'HARD'], [item.state_type for _, _, item in self.items])

    def command(self, *lines):
        for line in lines:
            self.sched.run_external_command('[%d] %s' % (time.time(), line))

    @staticmethod
    def values(brok):
        """What can be compared in a brok: the simple values, the ids of comments and downtimes."""
        brok.prepare()
        res = {prop: sorted(elt.id for elt in brok.data[prop])
               for prop in ('comments', 'downtimes') if prop in brok.data}
        res.update({prop: value for prop, value in brok.data.items()
                    if isinstance(value, (bool, int, float, str))})
        return res

    def assert_brokers_know(self, item, **wanted):
        """At the end of the turn, the brokers have the state of the scheduler."""
        self.sched.get_new_actions()
        self.sched.get_new_broks()
        shown = {}
        types = [name % item.my_type
                 for name in ('update_%s_status', '%s_check_result', '%s_next_schedule')]
        for brok in self.sched.broks:
            if brok.type in types:
                shown.update(self.values(brok))
        real = self.values(item.get_update_status_brok())
        self.assertEqual({}, {prop: (value, shown.get(prop)) for prop, value in real.items()
                              if value != shown.get(prop)})
        for prop, value in wanted.items():
            self.assertEqual(value, real[prop], prop)

    def test_acknowledgement_then_another_command(self):
        for kind, name, item in self.items:
            self.command('ACKNOWLEDGE_%s_PROBLEM;%s;2;0;0;admin;ack' % (kind, name),
                         'DISABLE_%s_NOTIFICATIONS;%s' % (kind, name))
            self.assert_brokers_know(item, problem_has_been_acknowledged=True,
                                     notifications_enabled=False)
            self.command('REMOVE_%s_ACKNOWLEDGEMENT;%s' % (kind, name),
                         'ENABLE_%s_NOTIFICATIONS;%s' % (kind, name))
            self.assert_brokers_know(item, problem_has_been_acknowledged=False,
                                     notifications_enabled=True)

    def test_acknowledgement_then_comment(self):
        for kind, name, item in self.items:
            self.command('ACKNOWLEDGE_%s_PROBLEM;%s;2;0;0;admin;ack' % (kind, name),
                         'ADD_%s_COMMENT;%s;1;admin;a comment' % (kind, name))
            self.assertEqual(2, len(item.comments))
            self.assert_brokers_know(item)

    def test_downtimes_that_start_and_end_together(self):
        now = int(time.time())
        for kind, name, item in self.items:
            for (start, end) in ((now, now + 60), (now + 65, now + 600)):
                self.command('SCHEDULE_%s_DOWNTIME;%s;%d;%d;1;0;0;admin;work' %
                             (kind, name, start, end))
        self.sched.update_downtimes_and_comments()
        for _, _, item in self.items:
            self.assertEqual(2, len(item.downtimes))
            self.assert_brokers_know(item, scheduled_downtime_depth=1)
        time.sleep(70)
        self.sched.update_downtimes_and_comments()
        for _, _, item in self.items:
            self.assertEqual(1, len(item.downtimes))
            self.assert_brokers_know(item, scheduled_downtime_depth=1)

    def test_check_planned_after_an_acknowledgement(self):
        for kind, name, item in self.items:
            self.command('ACKNOWLEDGE_%s_PROBLEM;%s;2;0;0;admin;ack' % (kind, name))
            old = item.next_chk
            time.sleep(3600)
            item.schedule()
            self.assertGreater(item.next_chk, old)
            self.assert_brokers_know(item, next_chk=item.next_chk)

    def test_contact(self):
        # Nothing waits in a contact
        contact = self.sched.contacts.find_by_name('ann')
        self.command('DISABLE_CONTACT_SVC_NOTIFICATIONS;ann')
        self.assert_brokers_know(contact, service_notifications_enabled=False)


if __name__ == '__main__':
    unittest.main()
