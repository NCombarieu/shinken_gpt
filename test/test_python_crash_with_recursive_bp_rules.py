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
from shinken_test import *


class TestConfig(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_python_crash_with_recursive_bp_rules.cfg')

    # A host with a rule on two hosts that have it as parent
    def test_dummy(self):
        host1 = self.sched.hosts.find_by_name("ht34-peret-2-dif0")
        host2 = self.sched.hosts.find_by_name("ht34-peret-2-dif1")
        bp_host = self.sched.hosts.find_by_name("ht34-peret-2")
        self.assertTrue(bp_host.got_business_rule)
        self.assertEqual([[bp_host], [bp_host]], [host1.parents, host2.parents])

        def states_after(count, exit_status, output):
            self.scheduler_loop(count, [[host1, exit_status, output], [host2, exit_status, output]])
            # Its three attempts, and one more loop to read the last one
            self.scheduler_loop(4, [[bp_host, None, None]], do_sleep=True)
            self.assertEqual({'HARD'}, {host.state_type for host in (host1, host2, bp_host)})
            return [host.state for host in (host1, host2, bp_host)]

        self.assertEqual(['UP', 'UP', 'UP'], states_after(1, 0, 'UP'))
        # The two hosts are down first, then unreachable because of their parent
        self.assertEqual(['UNREACHABLE', 'UNREACHABLE', 'DOWN'],
                         states_after(5, 2, 'DOWN | value1=1 value2=2'))
        self.assertEqual(['UP', 'UP', 'UP'], states_after(1, 0, 'UP | rtt=10'))


if __name__ == '__main__':
    unittest.main()
