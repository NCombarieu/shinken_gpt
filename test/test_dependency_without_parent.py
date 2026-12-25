#!/usr/bin/env python

# A host that has no parent, but a dependency on a host that is up, is notified.

from conf_from_text import ConfFromText, contacts, unittest


class TestDependencyWithoutParent(ConfFromText):

    def problem_after(self, master_state):
        self.load(contacts('admin') + """
define host{
    use                             gen-host
    host_name                       master
}
define host{
    use                             gen-host
    host_name                       server
    contacts                        admin
    notification_options            d,r
}
define hostdependency{
    host_name                       master
    dependent_host_name             server
    notification_failure_criteria   d
}
""")
        self.assert_correct()
        master = self.sched.hosts.find_by_name('master')
        server = self.sched.hosts.find_by_name('server')
        self.scheduler_loop(3, [[master, {'UP': 0, 'DOWN': 2}[master_state], ''],
                                [server, 2, 'DOWN']])
        self.assertEqual(('DOWN', 'HARD'), (server.state, server.state_type))
        self.assertEqual(server.is_problem, 'HOST NOTIFICATION: admin;server' in self.logs())
        return server.is_problem

    def test_master_up(self):
        self.assertTrue(self.problem_after('UP'))

    def test_master_down(self):
        self.assertFalse(self.problem_after('DOWN'))


if __name__ == '__main__':
    unittest.main()
