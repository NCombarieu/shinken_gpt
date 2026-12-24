#!/usr/bin/env python

# During an update machine by machine, the schedulers are updated first: they get their hosts,
# services and contacts from an older arbiter, that does not know the properties added since.

import pickle
import time

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = contacts('ann') + """
define host{
    use                         gen-host
    host_name                   h
    check_interval              5
    maintenance_checks_enabled  1
    maintenance_check_command   check
    maintenance_check_interval  5
    maintenance_check_period    24x7
    contacts                    ann
}
define service{
    use                         gen-service
    host_name                   h
    service_description         s
    contacts                    ann
}
define service{
    use                         gen-service
    host_name                   h
    service_description         t
    contacts                    ann
}
"""


class TestConfOfOlderArbiter(ConfFromText):

    # What the arbiter does not know
    unknown = ('maintenance_confirmed_at', 'modified_host_attributes',
               'modified_service_attributes')

    def get_scheduler_conf(self, arbiter_conf):
        conf = super().get_scheduler_conf(arbiter_conf)
        for items in (conf.hosts, conf.services, conf.contacts):
            for o in items:
                for prop in self.unknown:
                    if hasattr(o, prop):
                        delattr(o, prop)
        return conf

    def find(self):
        return (self.sched.hosts.find_by_name('h'),
                self.sched.services.find_srv_by_name_and_hostname('h', 's'),
                self.sched.contacts.find_by_name('ann'))

    def test_the_retention_is_saved(self):
        self.load(OBJECTS)
        self.assert_correct()
        host, service, contact = self.find()
        self.scheduler_loop(2, [[host, 0, 'UP'], [service, 2, 'CRITICAL']])
        for command in ('ACKNOWLEDGE_SVC_PROBLEM;h;s;2;0;1;admin;during the update',
                        'DISABLE_CONTACT_SVC_NOTIFICATIONS;ann'):
            self.sched.run_external_command('[%d] %s' % (time.time(), command))
        data = pickle.loads(pickle.dumps(self.sched.get_retention_data()))

        # Then the arbiter is updated too
        self.unknown = ()
        self.load(OBJECTS)
        self.sched.restore_retention_data(data)
        host, service, contact = self.find()
        self.assertEqual(('UP', 'CRITICAL', 'HARD'),
                         (host.state, service.state, service.state_type))
        self.assertTrue(service.problem_has_been_acknowledged)
        self.assertEqual(['during the update'], [c.comment for c in service.comments])
        self.assertFalse(contact.service_notifications_enabled)

    def test_maintenance(self):
        # The retention of the older scheduler says that the maintenance check began it
        self.load(OBJECTS)
        self.sched.restore_retention_data({'hosts': {'h': {
            'maintenance_state': 'MAINTENANCE', 'maintenance_state_id': 1}}})
        self.sched.update_downtimes_and_comments()
        self.assertTrue(self.find()[0].in_scheduled_downtime)

    def test_each_one_has_its_own_lists(self):
        self.unknown = ('comments', 'downtimes', 'notified_contacts')
        self.load(OBJECTS)
        service = self.find()[1]
        other = self.sched.services.find_srv_by_name_and_hostname('h', 't')
        self.assertEqual([], service.comments)
        self.assertIsNot(service.comments, other.comments)
        self.assertIsNot(service.notified_contacts, other.notified_contacts)


if __name__ == '__main__':
    unittest.main()
