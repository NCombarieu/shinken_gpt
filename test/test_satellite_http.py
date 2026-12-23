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

"""Dialogs of the pollers and reactionners through a real HTTP server."""

import socket
import threading
import types
import unittest

import bottle

from shinken.check import Check
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.schedulerdaemon import IChecks
from shinken.eventhandler import EventHandler
from shinken.http_client import HTTPClient, HTTPException
from shinken.http_daemon import HTTPDaemon
from shinken.satellite import IForArbiter
from shinken.scheduler import Scheduler


class TestSatelliteHTTP(unittest.TestCase):

    def serve(self, interface):
        """Publish an interface and return a client connected to it."""
        bottle.default_app().routes[:] = []
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        daemon = HTTPDaemon('127.0.0.1', port, 'cheroot', False, '', '', '', False, 2)
        daemon.register(interface)
        thread = threading.Thread(target=daemon.run, daemon=True)
        thread.start()

        def stop():
            daemon.shutdown()
            thread.join(2)
            bottle.default_app().routes[:] = []
        self.addCleanup(stop)
        client = HTTPClient('127.0.0.1', port, timeout=3)
        for _ in range(100):
            try:
                client.get('ping')
                return client
            except HTTPException:
                threading.Event().wait(0.05)
        self.fail('The HTTP daemon did not start')

    def get_actions(self, daemon, client, tags, module_types):
        """Commands given by the scheduler to a satellite."""
        daemon.poller_tags = daemon.reactionner_tags = tags
        daemon.q_by_mod = {module_type: {} for module_type in module_types}
        daemon.max_q_size = daemon.q_factor = 0
        daemon.schedulers = {0: {'name': 'scheduler-1', 'active': True, 'con': client,
                                 'actions': {}, 'wait_homerun': []}}
        received = []
        daemon.assign_to_a_queue = lambda action: received.append(action.command)
        daemon.do_get_new_actions()
        # The next satellite can take them again
        for action in list(self.scheduler.checks.values()) + list(self.scheduler.actions.values()):
            action.status = 'scheduled'
        return sorted(received)

    def test_tags_and_module_types_are_matched_exactly(self):
        checks = [Check('scheduled', 'c-%s-%s' % (tag, module_type), None, 0, poller_tag=tag,
                        module_type=module_type)
                  for tag in ('None', 'NoneX', 'dmz', 'dmz2') for module_type in ('fork', 'nrpe')]
        actions = [EventHandler('a-%s' % tag, reactionner_tag=tag)
                   for tag in ('None', 'dmz', 'dmz2')]
        for action in actions:
            action.t_to_go = 0
        self.scheduler = types.SimpleNamespace(
            checks={c.id: c for c in checks}, actions={a.id: a for a in actions}, nb_checks_send=0)
        self.scheduler.get_to_run_checks = types.MethodType(Scheduler.get_to_run_checks,
                                                            self.scheduler)
        client = self.serve(IChecks(self.scheduler))

        poller = Poller('', False, False, False, '', profile='')
        for tags, module_types, expected in (
                (['dmz2'], ['fork'], ['c-dmz2-fork']),
                (['dmz'], ['fork'], ['c-dmz-fork']),
                (['None'], ['fork'], ['c-None-fork']),
                (['NoneX'], ['fork'], ['c-NoneX-fork']),
                (['dmz', 'dmz2'], ['fork'], ['c-dmz-fork', 'c-dmz2-fork']),
                (['dmz'], ['nrpe_poller'], []),
                (['dmz'], ['fork', 'nrpe'], ['c-dmz-fork', 'c-dmz-nrpe']),
                ([], ['fork'], [])):
            self.assertEqual(expected, self.get_actions(poller, client, tags, module_types))

        reactionner = Reactionner('', False, False, False, '')
        self.assertEqual(['a-dmz2'], self.get_actions(reactionner, client, ['dmz2'], ['fork']))
        self.assertEqual(['a-None'], self.get_actions(reactionner, client, ['None'], ['fork']))
        self.assertEqual(['a-None', 'a-dmz'],
                         self.get_actions(reactionner, client, ['None', 'dmz'], ['fork']))

    def test_remove_a_scheduler(self):
        app = types.SimpleNamespace(schedulers={3: {}, 13: {}}, cur_conf={})
        client = self.serve(IForArbiter(app))
        client.get('remove_from_conf', {'sched_id': 3})
        self.assertEqual([13], list(app.schedulers))
        for unknown in (3, 'x', ''):
            client.get('remove_from_conf', {'sched_id': unknown})
        self.assertEqual([13], list(app.schedulers))


if __name__ == '__main__':
    unittest.main()
