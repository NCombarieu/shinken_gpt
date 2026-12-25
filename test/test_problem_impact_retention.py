#!/usr/bin/env python

# The retention does not have the links between the problems and their impacts.
# With enable_problem_impacts_states_reprocessing they are found again when it is
# loaded, without it they come back with the next checks.

import pickle

from conf_from_text import ConfFromText, unittest

OBJECTS = """
define host{
    use                 gen-host
    host_name           router
    notification_options d,r
}
define host{
    use                 gen-host
    host_name           server
    parents             router
    notification_options d,r
}
define service{
    use                 gen-service
    host_name           server
    service_description s1
}
"""


class TestProblemImpactRetention(ConfFromText):

    def restart(self, reprocessing):
        """Load the configuration with the retention of a scheduler where router is down."""
        params = ('enable_problem_impacts_states_change=1\n'
                  'enable_problem_impacts_states_reprocessing=%d\n' % reprocessing)
        self.load(OBJECTS, params)
        self.assert_correct()
        (router, server, service) = self.find_objects()
        self.scheduler_loop(3, [[router, 2, 'DOWN'], [server, 2, 'DOWN'],
                                [service, 2, 'CRITICAL']])
        before = self.links()
        retention = pickle.loads(pickle.dumps(self.sched.get_retention_data()))

        self.load(OBJECTS, params)
        self.sched.restore_retention_data(retention)
        self.assertEqual('DOWN', self.find_objects()[0].state)
        return before, self.links()

    def links(self):
        """What links the problems and their impacts, with names only."""
        return {item.get_full_name(): (
            item.is_problem, item.is_impact,
            sorted(other.get_full_name() for other in item.source_problems),
            sorted(other.get_full_name() for other in item.impacts))
            for item in self.find_objects()}

    def find_objects(self):
        return (self.sched.hosts.find_by_name('router'), self.sched.hosts.find_by_name('server'),
                self.sched.services.find_srv_by_name_and_hostname('server', 's1'))

    def test_reprocessing(self):
        (before, after) = self.restart(1)
        self.assertEqual((True, False, [], ['server', 'server/s1']), before['router'])
        self.assertEqual((False, True, ['router'], []), before['server'])
        self.assertEqual(before, after)

    def test_no_reprocessing(self):
        after = self.restart(0)[1]
        for name in ('router', 'server', 'server/s1'):
            self.assertEqual((False, False, [], []), after[name])


if __name__ == '__main__':
    unittest.main()
