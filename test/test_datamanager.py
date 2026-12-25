#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The data manager gives the lists of hosts and services of the interfaces."""

from conf_from_text import ConfFromText, unittest
from shinken.misc.datamanager import DataManager
from shinken.misc.regenerator import Regenerator

HOST = """
define host{
    use             gen-host
    host_name       %s
    business_impact %d
}
"""
SERVICE = """
define service{
    use             gen-service
    host_name       srv-a
    service_description     %s
    business_impact %d
}
"""


class TestDataManager(ConfFromText):

    # name: (business impact, state, state id, last state change)
    HOSTS = {'srv-a': (2, 'UP', 0, 10), 'srv-b': (2, 'DOWN', 1, 20), 'srv-c': (5, 'DOWN', 1, 50),
             'srv-d': (2, 'UNREACHABLE', 2, 30)}
    SERVICES = {'crit': (2, 'CRITICAL', 2, 40), 'warn': (2, 'WARNING', 1, 70),
                'unknown': (4, 'UNKNOWN', 3, 60), 'ok': (5, 'OK', 0, 80),
                'crit-2': (2, 'CRITICAL', 2, 15)}

    def setUp(self):
        self.load(''.join(HOST % (name, values[0]) for name, values in self.HOSTS.items()) +
                  ''.join(SERVICE % (name, values[0]) for name, values in self.SERVICES.items()))
        self.assert_correct()
        for name, values in self.HOSTS.items():
            self.set_state(self.sched.hosts.find_by_name(name), values)
        for name, values in self.SERVICES.items():
            self.set_state(self.sched.services.find_srv_by_name_and_hostname('srv-a', name), values)
        self.rg = Regenerator()
        self.rg.load_from_scheduler(self.sched)
        self.rg.tags = {'linux': 2, 'http': 1}
        self.rg.services_tags = {'web': 2, 'disk': 1}
        self.data = DataManager()
        self.data.load(self.rg)

    def set_state(self, obj, values):
        _, obj.state, obj.state_id, obj.last_state_change = values

    def full_names(self, objects):
        return [obj.get_full_name() for obj in objects]

    def test_problems_by_importance(self):
        """Business impact, then DOWN, CRITICAL, WARNING, UNREACHABLE or UNKNOWN, then name."""
        self.assertEqual(['srv-c', 'srv-a/unknown', 'srv-b', 'srv-a/crit', 'srv-a/crit-2',
                          'srv-a/warn', 'srv-d'], self.full_names(self.data.get_all_problems()))

    def test_last_problems(self):
        self.assertEqual(['srv-a/warn', 'srv-a/unknown', 'srv-c', 'srv-a/crit', 'srv-d', 'srv-b',
                          'srv-a/crit-2'], self.full_names(self.data.get_problems_time_sorted()))

    def test_acknowledged(self):
        self.sched.hosts.find_by_name('srv-c').problem_has_been_acknowledged = True
        self.assertNotIn('srv-c', self.full_names(self.data.get_all_problems()))
        self.assertIn('srv-c', self.full_names(self.data.get_all_problems(get_acknowledged=True)))

    def test_tags(self):
        self.assertEqual([('http', 1), ('linux', 2)], self.data.get_host_tags_sorted())
        self.assertEqual([('disk', 1), ('web', 2)], self.data.get_service_tags_sorted())

    def test_the_other_lists(self):
        """They are used by modules out of this project: at least they work."""
        for name in ('get_all_hosts_and_services', 'get_hostgroups_sorted', 'get_program_start',
                     'get_important_impacts', 'get_all_impacts', 'get_nb_problems',
                     'get_nb_impacts', 'get_nb_elements', 'get_important_elements',
                     'get_overall_state', 'get_overall_it_state', 'get_per_service_state',
                     'get_per_hosts_state', 'get_len_overall_state'):
            getattr(self.data, name)()
        service = self.data.get_service('srv-a', 'warn')
        self.assertEqual({'srv-a/crit', 'srv-a/crit-2', 'srv-a/unknown'},
                         set(self.full_names(self.data.guess_root_problems(service))))
        self.data.get_business_parents(service)
        self.data.get_hosts_tagged_with('linux')


if __name__ == '__main__':
    unittest.main()
