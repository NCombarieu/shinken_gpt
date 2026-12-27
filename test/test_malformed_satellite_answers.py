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

"""A malformed answer of another daemon must never stop a daemon.

A proxy page, a truncated answer or another version of Shinken used to raise
an exception up to the main loop, which stops the daemon. The answer is now
logged, the connection is dropped and made again on a later turn.
"""

import base64
import pickle
import unittest
import zlib
from unittest import mock

from shinken.brok import Brok
from shinken.check import Check
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller


def encode(obj):
    return base64.b64encode(zlib.compress(pickle.dumps(obj), 2))


class NotAllowed(object):
    pass


VALID = encode([Check('scheduled', 'x', None, 0)])
MALFORMED = {
    'junk': b'\xff\x00junk',
    'empty': b'',
    'html': b'<html>Bad gateway</html>',
    'truncated base64': VALID[:41],
    'truncated zlib': base64.b64encode(zlib.compress(pickle.dumps([1] * 500), 2)[:-6]),
    'truncated pickle': base64.b64encode(zlib.compress(pickle.dumps([1] * 500)[:-6], 2)),
    'bad pickle': base64.b64encode(zlib.compress(b'\x80\x04junk', 2)),
    'refused class': encode([NotAllowed()]),
    'not a list': encode(3),
    'nothing': encode(None),
    'not objects': encode([1, 'a']),
    # The client decodes the JSON answers
    'json null': None,
    'json object': {'a': 1},
}


class TestMalformedAnswers(unittest.TestCase):

    def get_poller(self):
        poller = Poller('', False, False, False, '', profile='')
        poller.max_q_size = poller.q_factor = 0
        poller.poller_tags = poller.reactionner_tags = ['None']
        poller.schedulers[0] = {
            'name': 'scheduler-1', 'uri': 'http://192.0.2.1:7768/', 'active': True, 'con': None,
            'running_id': 0, 'timeout': 3, 'data_timeout': 120, 'hard_ssl_name_check': False,
            'wait_homerun': [], 'actions': {}}
        return poller

    def get_broker(self):
        broker = Broker('', False, False, False, '')
        broker.broks_batch = 0
        broker.schedulers[0] = {
            'name': 'scheduler-1', 'uri': 'http://192.0.2.1:7768/', 'active': True, 'con': None,
            'running_id': 0, 'timeout': 3, 'data_timeout': 120, 'hard_ssl_name_check': False,
            'broks': [], 'last_connection': 0, 'instance_id': 0}
        return broker

    def test_running_id(self):
        for daemon, client in ((self.get_poller(), 'shinken.satellite.HTTPClient'),
                               (self.get_broker(), 'shinken.daemons.brokerdaemon.HTTPClient')):
            link = daemon.schedulers[0]
            with mock.patch(client) as http_client:
                for answer in (b'<html>', '', 'junk', None, [], {}):
                    http_client.return_value.get.return_value = answer
                    link['last_connection'] = 0
                    daemon.pynag_con_init(0)
                    self.assertIsNone(link['con'], repr(answer))
                http_client.return_value.get.return_value = '1797772940.84'
                link['last_connection'] = 0
                daemon.pynag_con_init(0)
            self.assertIs(http_client.return_value, link['con'])
            self.assertEqual(1797772940.84, link['running_id'])

    def test_actions_of_a_scheduler(self):
        poller = self.get_poller()
        poller.assign_to_a_queue = mock.Mock()
        for name, answer in MALFORMED.items():
            with self.subTest(name):
                con = poller.schedulers[0]['con'] = mock.Mock()
                con.get.return_value = answer
                poller.do_get_new_actions()
                self.assertIsNone(poller.schedulers[0]['con'])
        poller.assign_to_a_queue.assert_not_called()
        con = poller.schedulers[0]['con'] = mock.Mock()
        con.get.return_value = VALID
        poller.do_get_new_actions()
        self.assertEqual(1, poller.assign_to_a_queue.call_count)
        self.assertIs(con, poller.schedulers[0]['con'])

    def test_broks_of_a_scheduler(self):
        broker = self.get_broker()
        for name, answer in MALFORMED.items():
            with self.subTest(name):
                con = broker.schedulers[0]['con'] = mock.Mock()
                con.get.return_value = answer
                broker.get_new_broks()
                self.assertIsNone(broker.schedulers[0]['con'])
        self.assertEqual(0, len(broker.broks))
        con = broker.schedulers[0]['con'] = mock.Mock()
        con.get.return_value = encode([Brok('test', {})])
        broker.get_new_broks()
        self.assertEqual(1, len(broker.broks))

    def test_answer_too_large_once_decompressed(self):
        """The limit is the one of the arguments that a daemon receives"""
        size = len(zlib.decompress(base64.b64decode(VALID)))
        for limit in (size - 1, size):
            poller = self.get_poller()
            poller.assign_to_a_queue = mock.Mock()
            con = poller.schedulers[0]['con'] = mock.Mock()
            con.get.return_value = VALID
            with mock.patch('shinken.http_daemon.MAX_ARGUMENT_SIZE', limit):
                poller.do_get_new_actions()
            self.assertEqual(limit == size, poller.schedulers[0]['con'] is con)
            self.assertEqual(int(limit == size), poller.assign_to_a_queue.call_count)


if __name__ == '__main__':
    unittest.main()
