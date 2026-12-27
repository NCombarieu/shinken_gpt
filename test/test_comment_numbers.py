"""The number of a comment or of a downtime is enough to delete it, with several schedulers.

DEL_HOST_COMMENT and the other commands like it go to all the schedulers, with only a number.
"""

import pickle
import time
from unittest import mock

from conf_from_text import ConfFromText, contacts, unittest

from shinken.comment import Comment
from shinken.downtime import Downtime

HOSTS = contacts('ann', 'bob') + ''.join("""
define host{
    use                 gen-host
    host_name           h%d
    hostgroups          all
    contacts            ann,bob
}
define service{
    use                 gen-service
    host_name           h%d
    service_description web
}
""" % (n, n) for n in range(5)) + """
define hostgroup{
    hostgroup_name      all
}
"""


class TestNumbers(ConfFromText):

    def start_scheduler(self, instance_id):
        """In its own process, the classes would be new too"""
        for cls in Comment, Downtime:
            patch = mock.patch.object(cls, 'id', 1)
            patch.start()
            self.addCleanup(patch.stop)
        self.load(HOSTS)
        self.assert_correct()
        self.sched.conf.instance_id = instance_id
        self.sched.load_conf(self.sched.conf, in_test=True)
        return self.sched

    def command(self, *lines, scheds=()):
        for sched in scheds or [self.sched]:
            for line in lines:
                sched.run_external_command('[%d] %s' % (time.time(), line))
            sched.update_downtimes_and_comments()

    def add_comments_and_downtimes(self, sched):
        now = int(time.time())
        args = '%d;%d;1;0;0;admin;works' % (now, now + 600)
        self.command('ADD_HOST_COMMENT;h0;1;admin;x', 'ADD_SVC_COMMENT;h0;web;1;admin;x',
                     'SCHEDULE_HOSTGROUP_HOST_DOWNTIME;all;' + args,
                     'SCHEDULE_HOSTGROUP_SVC_DOWNTIME;all;' + args,
                     'PROCESS_HOST_CHECK_RESULT;h1;2;lost', scheds=[sched])
        host = sched.hosts.find_by_name('h1')
        host.state = 'DOWN'
        self.command('ACKNOWLEDGE_HOST_PROBLEM;h1;1;0;1;admin;seen', scheds=[sched])
        self.assertEqual((13, 10), (len(sched.comments), len(sched.downtimes)))

    def test_two_schedulers_at_the_same_time(self):
        # A clock that stands still: all the dates are the same
        with mock.patch('time.time', return_value=time.time()):
            one = self.start_scheduler(0)
            self.add_comments_and_downtimes(one)
            two = self.start_scheduler(1)
            self.add_comments_and_downtimes(two)
        for elements in 'comments', 'downtimes':
            ours, others = getattr(one, elements), getattr(two, elements)
            self.assertEqual(set(), set(ours) & set(others))
            # The clients of Livestatus read them as JSON or in a double
            for number in list(ours) + list(others):
                self.assertIs(int, type(number))
                self.assertLess(number, 2 ** 53)

        for obj in one.hosts.find_by_name('h0'), one.services.find_srv_by_name_and_hostname(
                'h0', 'web'):
            kind = 'HOST' if obj.my_type == 'host' else 'SVC'
            comment = [c for c in obj.comments if c.comment == 'x'][0]
            self.command('DEL_%s_COMMENT;%d' % (kind, comment.id),
                         'DEL_%s_DOWNTIME;%d' % (kind, obj.downtimes[0].id), scheds=[one, two])
            self.assertEqual(([], []), (obj.comments, obj.downtimes))
        self.assertEqual((9, 8), (len(one.comments), len(one.downtimes)))
        self.assertEqual((13, 10), (len(two.comments), len(two.downtimes)))

    def test_clock_that_goes_back(self):
        self.start_scheduler(2)
        host = self.sched.hosts.find_by_name('h0')
        numbers = {cls: [] for cls in (Comment, Downtime)}
        for offset in 0, 0, -3600, -3600, 10, 0, -86400:
            with mock.patch('time.time', return_value=1.7e9 + offset):
                downtime = Downtime(host, 1, 2, True, 0, 0, 'admin', 'x')
                numbers[Downtime].append(downtime.id)
                numbers[Comment].extend([downtime.comment_id,
                                         Comment(host, True, 'admin', 'x', 1, 1, 1, False, 0).id])
        for given in numbers.values():
            self.assertEqual(sorted(set(given)), given)
            self.assertEqual({2}, {number % 1000 for number in given})

    def test_many_schedulers(self):
        """The arbiter numbers the configurations of the schedulers from 0"""
        host = mock.Mock(my_type='host')
        with mock.patch('time.time', return_value=time.time()):
            numbers = set()
            for host.instance_id in range(1000):
                with mock.patch.object(Comment, 'id', 1):
                    numbers.update(Comment(host, True, 'a', 'x', 1, 1, 1, False, 0).id
                                   for _ in range(3))
        self.assertEqual(3000, len(numbers))

    def restart_with_the_retention(self, scheds, instance_id):
        """This scheduler gets the hosts of all of them: a different one from each"""
        data = [pickle.loads(pickle.dumps(sched.get_retention_data())) for sched in scheds]
        self.start_scheduler(instance_id)
        for number, saved in enumerate(data):
            name = 'h%d' % number
            self.sched.restore_retention_data({
                'hosts': {name: saved['hosts'][name]},
                'services': {(name, 'web'): saved['services'][name, 'web']}})
        return self.sched

    def test_after_a_restart(self):
        """The clock went back during the restart: the numbers of the retention stay"""
        with mock.patch('time.time', return_value=1.7e9):
            one = self.start_scheduler(0)
            self.add_comments_and_downtimes(one)
        saved = one.hosts.find_by_name('h0')
        with mock.patch('time.time', return_value=1.6e9):
            sched = self.restart_with_the_retention([one], 0)
            restored = sched.hosts.find_by_name('h0')
            for elements in 'comments', 'downtimes':
                self.assertEqual([elt.id for elt in getattr(saved, elements)],
                                 [elt.id for elt in getattr(restored, elements)])
            old = max(sched.comments), max(sched.downtimes)
            self.command('ADD_HOST_COMMENT;h2;1;admin;new',
                         'SCHEDULE_HOST_DOWNTIME;h2;1599999999;1600000999;1;0;0;admin;new')
        host = sched.hosts.find_by_name('h2')
        self.assertGreater(min(c.id for c in host.comments), old[0])
        self.assertGreater(host.downtimes[0].id, old[1])

    def test_numbers_of_the_older_versions(self):
        """Comments from 1 in each scheduler, downtimes with the same date"""
        scheds = []
        for instance_id in range(2):
            sched = self.start_scheduler(instance_id)
            for number in range(5):
                self.command('ADD_HOST_COMMENT;h%d;1;admin;old' % number)
                sched.hosts.find_by_name('h%d' % number).comments[0].id = 1
            scheds.append(sched)
        for sched in scheds:
            for name in 'h0', 'h1':
                self.command('SCHEDULE_HOST_DOWNTIME;%s;1;%d;1;0;0;admin;old' % (
                    name, time.time() + 600), scheds=[sched])
            for name in 'h0', 'h1':
                host = sched.hosts.find_by_name(name)
                # All the ones of a maintenance_period start together too
                host.downtimes[0].id = host.in_maintenance = 1700000000000000

        sched = self.restart_with_the_retention(scheds, 0)
        hosts = [sched.hosts.find_by_name(name) for name in ('h0', 'h1')]
        # The first one keeps its numbers, and nothing is lost
        self.assertEqual(1, hosts[0].comments[0].id)
        self.assertEqual(1700000000000000, hosts[0].downtimes[0].id)
        self.assertEqual({c.id: c for host in hosts for c in host.comments}, sched.comments)
        self.assertEqual({dt.id: dt for host in hosts for dt in host.downtimes}, sched.downtimes)
        self.assertEqual((4, 2), (len(sched.comments), len(sched.downtimes)))
        self.assertEqual([host.downtimes[0].id for host in hosts],
                         [host.in_maintenance for host in hosts])
        # These hosts have no maintenance_period: it would end them
        hosts[0].in_maintenance = hosts[1].in_maintenance = None
        self.command('DEL_HOST_COMMENT;1', 'DEL_HOST_DOWNTIME;1700000000000000')
        self.assertEqual(['old'], [c.comment for c in hosts[1].comments if c.entry_type == 1])
        self.assertEqual(([], 1), (hosts[0].downtimes, len(hosts[1].downtimes)))

    def test_downtimes_of_the_contacts(self):
        """Each scheduler has a copy of them: one number, whatever they did before"""
        one, two = self.start_scheduler(0), self.start_scheduler(1)
        now = int(time.time())
        command = 'SCHEDULE_CONTACT_DOWNTIME;%%s;%d;%d;admin;away' % (now, now + 600)
        self.command('SCHEDULE_CONTACT_DOWNTIME;bob;1;2;admin;over', scheds=[one])
        self.assertEqual({}, one.contact_downtimes)
        self.command(command % 'ann', scheds=[one, two])
        self.command(command % 'bob', scheds=[two, one])

        def look():
            for sched in one, two:
                downtimes = {name: sched.contacts.find_by_name(name).downtimes
                             for name in ('ann', 'bob')}
                self.assertEqual({dt.id: dt for name in downtimes for dt in downtimes[name]},
                                 sched.contact_downtimes)
                yield {name: [(dt.id, dt.is_in_effect) for dt in downtimes[name]]
                       for name in downtimes}
        first, second = look()
        self.assertEqual(first, second)
        self.assertEqual([1, 1], [len(first['ann']), len(first['bob'])])
        self.command('DEL_CONTACT_DOWNTIME;%d' % first['ann'][0][0], scheds=[one, two])
        for downtimes in look():
            self.assertEqual({'ann': [], 'bob': first['bob']}, downtimes)
        # The same one, twice, and again after its end
        self.command(command % 'ann', command % 'ann', scheds=[one, two])
        self.assertEqual([first, first], list(look()))
        for lines in ['DEL_CONTACT_DOWNTIME;%d' % first['ann'][0][0]], [command % 'ann']:
            for sched in one, two:
                sched.run_external_command('[%d] %s' % (now, lines[0]))
        for sched in one, two:
            sched.update_downtimes_and_comments()
        self.assertEqual([first, first], list(look()))


if __name__ == '__main__':
    unittest.main()
