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
import contextlib
import io
import pickle
from shinken_test import *


class TestCheckModulations(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_checkmodulations.cfg')

    def test_dummy(self):
        #
        # Config is not correct because of a wrong relative path
        # in the main config file
        #
        print("Get the hosts and services")
        now = time.time()
        host = self.sched.hosts.find_by_name("host_modulated")
        self.assertIsNot(host, None)
        print(host.checkmodulations)

        mod = self.sched.checkmodulations.find_by_name("MODULATION")
        self.assertIsNot(mod, None)

        self.assertIn(mod, host.checkmodulations)

        c = None
        for c in host.checks_in_progress:
            print(c.command)
            self.assertEqual('plugins/nothing VALUE', c.command)

    # A scheduler gets a pickled configuration, where the commands are only
    # names, and links them again.
    def test_modulated_commands_in_a_scheduler(self):
        conf = pickle.loads(pickle.dumps(self.conf, pickle.HIGHEST_PROTOCOL))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            conf.late_linkify()
        self.assertEqual('', out.getvalue())
        host = conf.hosts.find_by_name('host_modulated')
        svc = conf.services.find_srv_by_name_and_hostname('host_modulated', 'service_modulated')
        for (item, value) in ((host, 'VALUE'), (svc, 'SERVICE_VALUE')):
            # Forget the check scheduled by setUp, already resolved
            item.checks_in_progress = []
            item.launch_check(time.time(), force=True)
            self.assertEqual('plugins/nothing ' + value, item.checks_in_progress[-1].command)


if __name__ == '__main__':
    unittest.main()
