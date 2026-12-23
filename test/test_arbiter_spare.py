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

"""The spare arbiter: it takes the configuration of its master, and its place."""

import unittest

from fake_satellites import FakeSatellitesTest

from shinken.daemons.arbiterdaemon import Arbiter


class TestArbiterSpare(FakeSatellitesTest):

    def get_spare(self):
        spare = Arbiter([''], False, False, False, False, None, arb_name='arbiter-spare')
        # The daemon took the log lines for itself
        self.log.load_obj(self.sched)
        spare.me = self.link('arbiter-spare')
        spare.host, spare.port = spare.me.address, spare.me.port
        return spare

    def test_configuration_of_the_master(self):
        spare = self.get_spare()
        self.assertFalse(spare.interface.have_conf(str(self.arbiter_conf.magic_hash)))
        spare.interface.put_conf(self.arbiter_conf.whole_conf_pack)
        self.assertFalse(spare.must_run)
        spare.setup_new_conf()
        self.assertIsNone(spare.new_conf)
        self.assertIs(spare.conf, spare.cur_conf)
        self.assertTrue(spare.interface.have_conf(str(self.arbiter_conf.magic_hash)))
        self.assertEqual(4, len(spare.conf.hosts))
        # It is still the spare, and knows itself among the arbiters of the master
        self.assertIs(spare.conf.arbiters.find_by_name('arbiter-spare'), spare.me)
        self.assertEqual(['arbiter-spare'], [arb.get_name() for arb in spare.conf.arbiters
                                             if arb.is_me('')])


if __name__ == '__main__':
    unittest.main()
