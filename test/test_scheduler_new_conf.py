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

"""The scheduler daemon loads a configuration sent by the arbiter."""

import pickle
from unittest import mock

from shinken_test import *


def satellite(name, port, use_ssl):
    return {'name': name, 'address': '192.0.2.1', 'port': port, 'use_ssl': use_ssl,
            'passive': True, 'active': True}


class TestSchedulerNewConf(ShinkenTest):

    def _setup_new_conf(self, pollers, reactionners, satellitemap=None):
        d = self.scheddaemon
        d.aggressive_memory_management = False
        if not hasattr(d, 'pollers'):
            d.pollers = {}
            d.reactionners = {}
        d.http_daemon = mock.Mock()
        d.new_conf = {
            'conf': pickle.dumps(self.conf), 'instance_name': 'scheduler-1', 'push_flavor': 1,
            'override_conf': {'satellitemap': satellitemap or {}}, 'modules': [],
            'satellites': {'pollers': pollers, 'reactionners': reactionners},
            'skip_initial_broks': False, 'accept_passive_unknown_check_results': False,
            'api_key': '', 'secret': '', 'http_proxy': '', 'statsd_host': '', 'statsd_port': 0,
            'statsd_prefix': '', 'statsd_enabled': False, 'statsd_interval': 5,
            'statsd_types': None, 'statsd_pattern': '', 'harakiri_threshold': None}
        d.setup_new_conf()
        return d

    def test_uri_of_the_reactionners(self):
        """It depends on their use_ssl, not on the one of the last poller"""
        for poller_ssl, reactionner_ssl in ((None, True), (None, False), (False, True),
                                            (True, False), (True, True)):
            pollers = {} if poller_ssl is None else {0: satellite('poller-1', 7771, poller_ssl)}
            d = self._setup_new_conf(pollers, {0: satellite('reac-1', 7769, reactionner_ssl)})
            self.assertEqual('%s://192.0.2.1:7769/' % ('https' if reactionner_ssl else 'http'),
                             d.reactionners[0]['uri'])
            if pollers:
                self.assertEqual('%s://192.0.2.1:7771/' % ('https' if poller_ssl else 'http'),
                                 d.pollers[0]['uri'])

    def test_uri_with_a_satellitemap(self):
        d = self._setup_new_conf({}, {0: satellite('reac-1', 7769, False)},
                                 {'reac-1': {'port': 17769, 'use_ssl': True}})
        self.assertEqual('https://192.0.2.1:17769/', d.reactionners[0]['uri'])

    def test_satellites_of_the_previous_conf(self):
        """A passive satellite that was removed must not be contacted any more"""
        self._setup_new_conf({0: satellite('poller-1', 7771, False),
                              1: satellite('poller-2', 7771, False)},
                             {0: satellite('reac-1', 7769, False)})
        d = self._setup_new_conf({1: satellite('poller-2', 7771, False)},
                                 {2: satellite('reac-2', 7769, False)})
        for sats, expected in ((d.pollers, [1]), (d.sched.pollers, [1]),
                               (d.reactionners, [2]), (d.sched.reactionners, [2])):
            self.assertEqual(expected, list(sats))


if __name__ == '__main__':
    unittest.main()
