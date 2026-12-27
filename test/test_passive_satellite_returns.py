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

"""The scheduler pulls the results of passive pollers and reactionners.

``get_returns`` answers with a raw pickle (bytes). The scheduler used to
convert it to ``str`` before unpickling, which lost every result.
"""

import pickle
import queue
from unittest import mock

from http_test_server import http_daemon_serving
from shinken_test import *
from shinken.check import Check
from shinken.daemons.pollerdaemon import Poller
from shinken.eventhandler import EventHandler
from shinken.http_client import HTTPClient, HTTPException, HTTPNotReady
from shinken.satellite import ISchedulers


class FakeCon(object):
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def get(self, path, args={}, wait='short'):
        self.calls.append(path)
        if path == 'ping':
            return 'pong'
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload

    def post(self, path, args):
        self.calls.append(path)
        if isinstance(self.payload, Exception):
            raise self.payload
        self.pushed = args['actions']


class TestPassiveSatelliteReturns(ShinkenTest):

    def _link(self, payload):
        con = FakeCon(payload)
        return con, {'instance_id': 0, 'name': 'passive-sat', 'passive': True,
                     'con': con, 'poller_tags': ['None'], 'reactionner_tags': ['None']}

    def test_poller_results_are_unpickled_from_bytes(self):
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        chk = Check('done', 'check_dummy é', svc, time.time())
        chk.output = 'OK - données reçues'
        con, link = self._link(pickle.dumps([chk], pickle.HIGHEST_PROTOCOL))
        self.sched.pollers = {0: link}
        self.sched.reactionners = {}
        self.sched.waiting_results = []

        self.sched.get_actions_from_passives_satellites()

        self.assertEqual(['ping', 'get_returns'], con.calls)
        self.assertEqual(1, len(self.sched.waiting_results))
        res = self.sched.waiting_results[0]
        self.assertEqual('OK - données reçues', res.output)
        self.assertEqual(1, res.check_type)  # flagged as passive

    def test_reactionner_results_are_unpickled_from_bytes(self):
        host = self.sched.hosts.find_by_name("test_host_0")
        ev = EventHandler('handler', ref=host)
        con, link = self._link(pickle.dumps([ev]))
        self.sched.pollers = {}
        self.sched.reactionners = {0: link}
        self.sched.waiting_results = []
        self.sched.get_actions_from_passives_satellites()
        self.assertEqual(1, len(self.sched.waiting_results))

    def test_malicious_payload_is_dropped(self):
        payload = b"cos\nsystem\n(S'true'\ntR."
        con, link = self._link(payload)
        self.sched.pollers = {0: link}
        self.sched.reactionners = {}
        self.sched.waiting_results = []
        self.sched.get_actions_from_passives_satellites()
        self.assertEqual([], self.sched.waiting_results)

    def _links(self, *payloads):
        """Several passive satellites, for the pollers and for the reactionners"""
        links = {}
        for i, payload in enumerate(payloads):
            links[i] = self._link(payload)[1]
            links[i].update({'instance_id': i, 'name': 'passive-%d' % i,
                             'last_connection': time.monotonic()})
        return links

    def test_a_bad_satellite_does_not_stop_the_other_ones(self):
        host = self.sched.hosts.find_by_name("test_host_0")
        good = pickle.dumps([EventHandler('handler', ref=host)])
        for kind in ('poller', 'reactionner'):
            for bad in (b'garbage', b'', 'text', b"cos\nsystem\n(S'true'\ntR.", pickle.dumps(12),
                        pickle.dumps(['text']), HTTPException('timeout'), KeyError('x')):
                links = self._links(bad, good)
                self.sched.pollers = links if kind == 'poller' else {}
                self.sched.reactionners = links if kind == 'reactionner' else {}
                self.sched.waiting_results = []
                self.clear_logs()
                self.sched.get_actions_from_passives_satellites()
                self.assertEqual(1, len(self.sched.waiting_results), (kind, bad))
                self.assertIsNone(links[0]['con'])
                self.assertIsNotNone(links[1]['con'])
                self.assert_any_log_match('%s passive-0' % kind)

    def test_failed_push(self):
        """The actions are given to the next satellite, not kept until they are orphans"""
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        ev = EventHandler('handler', ref=svc)
        chk = Check('scheduled', 'check_dummy', svc, 0)
        for kind, action, queue in (('poller', chk, 'checks'), ('reactionner', ev, 'actions')):
            links = self._links(HTTPException('refused'), b'')
            self.sched.pollers = links if kind == 'poller' else {}
            self.sched.reactionners = links if kind == 'reactionner' else {}
            setattr(self.sched, queue, {action.id: action})
            con = links[1]['con']
            self.sched.push_actions_to_passives_satellites()
            self.assertEqual([action.id], [a.id for a in con.pushed])
            self.assertEqual(('inpoller', 'passive-1'), (action.status, action.worker))
            self.assert_any_log_match('Cannot send 1 actions to the %s passive-0' % kind)

            # All of them are down
            action.status = 'scheduled'
            con.payload = KeyError('not initialized')
            self.sched.push_actions_to_passives_satellites()
            self.assertEqual(('scheduled', 'none'), (action.status, action.worker))
            self.assertEqual([None, None], [p['con'] for p in links.values()])

    def test_spare_satellite(self):
        """It refuses the actions while another one works: this is not a problem to report"""
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        chk = Check('scheduled', 'check_dummy', svc, 0)
        links = self._links(HTTPNotReady('error 503'), b'')
        spare, other = links[0]['con'], links[1]['con']
        self.sched.pollers, self.sched.reactionners = links, {}
        now = [1000]
        with mock.patch('time.monotonic', lambda: now[0]):
            for turn in range(20):
                now[0] = 1000 + turn
                chk.status = 'scheduled'
                self.sched.checks = {chk.id: chk}
                self.sched.push_actions_to_passives_satellites()
                self.assertEqual(('inpoller', 'passive-1'), (chk.status, chk.worker))
            self.assertEqual((4, 20), (len(spare.calls), len(other.calls)))
            self.assertIsNotNone(links[0]['con'])
            self.assertEqual([], self.get_log_match('WARNING'))
            self.assertEqual(1, len(self.get_log_match('passive-0 takes no action for now')))
            # The other one died, and the arbiter gave its job to the spare
            spare.payload = None
            now[0] += 5
            chk.status = 'scheduled'
            self.sched.push_actions_to_passives_satellites()
        self.assertEqual([chk.id], [a.id for a in spare.pushed])
        self.assertEqual(1, len(self.get_log_match('passive-0 takes our actions now')))

    def test_nothing_to_send(self):
        links = self._links(b'')
        self.sched.pollers, self.sched.reactionners, self.sched.checks = links, {}, {}
        self.sched.push_actions_to_passives_satellites()
        self.assertEqual([], links[0]['con'].calls)

    def test_satellite_never_connected(self):
        links = self._links(b'')
        del links[0]['con']
        self.sched.pollers = links
        self.sched.reactionners = {}
        self.sched.push_actions_to_passives_satellites()
        self.sched.get_actions_from_passives_satellites()

    def test_a_check_goes_and_comes_back_by_http(self):
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        chk = Check('scheduled', "echo 'CRITICAL - données'; exit 2", svc, 0)
        self.sched.checks = {chk.id: chk}
        poller = Poller('', False, False, False, '', profile='')
        poller.schedulers = {self.sched.instance_id: {'actions': {}, 'wait_homerun': [],
                                                      'push_flavor': 41}}
        poller.q_by_mod = {'fork': {0: queue.Queue()}}
        poller.results_batch = 0
        with http_daemon_serving(ISchedulers(poller)) as port:
            _, link = self._link(None)
            link['con'] = HTTPClient('127.0.0.1', port, timeout=3)
            self.sched.pollers = {0: link}
            self.sched.reactionners = {}
            self.sched.push_flavor = 40
            self.sched.push_actions_to_passives_satellites()
            self.assertEqual(('scheduled', 'none'), (chk.status, chk.worker))
            self.assertIsNotNone(link['con'])
            self.sched.push_flavor = 41
            del link['refuses_until']
            self.sched.push_actions_to_passives_satellites()
            self.assertEqual(('inpoller', 'passive-sat'), (chk.status, chk.worker))

            # What a worker of the poller does
            received = poller.q_by_mod['fork'][0].get_nowait().get_data()
            self.assertEqual((chk.id, chk.command), (received.id, received.command))
            received.execute()
            received.process.wait(10)
            received.check_finished(8000)
            poller.manage_action_return(received)

            self.sched.get_actions_from_passives_satellites()
        self.assertIsNotNone(link['con'])
        result, = self.sched.waiting_results
        self.sched.put_results(result)
        self.assertEqual(('waitconsume', 2, 'CRITICAL - données'),
                         (chk.status, chk.exit_status, chk.output))


if __name__ == '__main__':
    unittest.main()
