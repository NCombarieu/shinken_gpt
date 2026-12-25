#!/usr/bin/env python
# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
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

#
# This file is used to test reading and processing of config files
#

from __future__ import print_function
from __future__ import absolute_import
import copy

from conf_from_text import ConfFromText
from shinken_test import *


class TestCritMod(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_critmodulation.cfg')

    def test_critmodulation_def(self):
        #
        # Config is not correct because of a wrong relative path
        # in the main config file
        #
        print("Get our criticity modulation")
        cm = self.sched.conf.businessimpactmodulations.find_by_name('CritMod')
        self.assertIsNot(cm, None)
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        print(svc.business_impact_modulations)
        self.assertIn(cm, svc.business_impact_modulations)

    def test_critmodulation_without_period(self):
        cm = self.sched.conf.businessimpactmodulations.find_by_name('AlwaysCritMod')
        self.assertIs(None, cm.modulation_period)
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        svc.business_impact_modulations = [cm]
        svc.update_business_impact_value()
        self.assertEqual(4, svc.business_impact)

    def test_a_problem_gets_its_own_value_back(self):
        """At the end of a modulation, or when an impact is worth less, even with impacts"""
        always = self.sched.conf.businessimpactmodulations.find_by_name('AlwaysCritMod')
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        impact = copy.copy(svc)
        own = svc.business_impact
        svc.is_problem = True
        svc.impacts = [impact]
        for modulations, value, expected in (([always], 1, 4), ([], 1, own), ([], 5, 5),
                                             ([], 1, own)):
            svc.business_impact_modulations = modulations
            impact.business_impact = value
            self.sched.update_business_values()
            self.assertEqual(expected, svc.business_impact)

    def test_a_chain_of_problems_in_one_minute(self):
        """Each one is the impact of the one before"""
        always = self.sched.conf.businessimpactmodulations.find_by_name('AlwaysCritMod')
        chain = list(self.sched.iter_hosts_and_services())[:3]
        self.assertEqual(len(chain), 3)
        for item in chain:
            item.is_problem = True
            item.my_own_business_impact = 2
        for order in (chain, chain[::-1]):
            for item, impact in zip(order, order[1:]):
                item.impacts = [impact]
            order[-1].impacts = []
            for modulations, expected in (([always], 4), ([], 2)):
                order[-1].business_impact_modulations = modulations
                self.sched.update_business_values()
                self.assertEqual([expected] * 3, [item.business_impact for item in order])


class TestOwnImpact(ConfFromText):

    def test_a_problem_is_not_its_own_impact(self):
        """A host that is a business rule over its own services"""
        self.load('''
define businessimpactmodulation{
    business_impact_modulation_name  vital
    business_impact                  5
}
define host{
    use                          gen-host
    host_name                    h1
    check_command                bp_rule!h1,a & h1,b
    business_impact_modulations  vital
}
define service{
    use                     gen-service
    host_name               h1
    service_description     a
}
define service{
    use                     gen-service
    host_name               h1
    service_description     b
}
''', 'enable_problem_impacts_states_change=1\n')
        self.assert_correct()
        host = self.sched.hosts.find_by_name('h1')
        service = self.sched.services.find_srv_by_name_and_hostname('h1', 'a')
        self.scheduler_loop(3, [[service, 2, 'ko']], verbose=False)
        self.sched.update_business_values()
        self.assertEqual(5, service.business_impact)
        self.assertIn(host, service.impacts)
        self.assertNotIn(service, service.impacts)
        for item in self.sched.iter_hosts_and_services():  # the services have the one of the host
            item.business_impact_modulations = []
        self.scheduler_loop(2, [[service, 0, 'ok']], verbose=False)
        self.sched.update_business_values()
        self.assertEqual((2, []), (service.business_impact, service.impacts))


if __name__ == '__main__':
    unittest.main()
