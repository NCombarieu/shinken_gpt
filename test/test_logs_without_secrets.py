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

"""The logs are read by more people than the configuration: no password in them."""

import logging
import unittest
from unittest import mock

from shinken_test import *  # noqa: F401,F403 (fakes the time functions first)

from shinken.action import Action
from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.log import logger
from shinken.worker import Worker

PASSWORD = 'pass-in-clear'


class Records(logging.Handler):
    def __init__(self):
        logging.Handler.__init__(self)
        self.lines = []

    def emit(self, record):
        self.lines.append((record.levelno, record.getMessage()))

    def text(self, level=logging.DEBUG):
        return '\n'.join(line for (levelno, line) in self.lines if levelno >= level)


class TestLogsWithoutSecrets(unittest.TestCase):
    def setUp(self):
        self.records = Records()
        for attribute in ('handlers', 'name', 'log_set'):
            self.addCleanup(setattr, logger, attribute, getattr(logger, attribute))
        logger.handlers = [self.records]
        logger.log_set = True
        patcher = mock.patch.object(logger, 'isEnabledFor', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def get_conf(self, name):
        """A configuration, as sent by the arbiter."""
        conf = dict.fromkeys(('api_key', 'secret', 'http_proxy', 'statsd_host', 'statsd_prefix',
                              'statsd_pattern', 'statsd_types'), PASSWORD)
        conf.update(statsd_enabled=False, statsd_port=8125, statsd_interval=5, broks_batch=0,
                    harakiri_threshold=None, use_timezone='NOTSET', modules=[], satellitemap={},
                    passive=True, max_workers=1, min_workers=1, processes_by_worker=1,
                    max_q_size=0, q_factor=0, results_batch=0, polling_interval=1,
                    direct_routing=False, accept_passive_unknown_check_results=False)
        conf[name] = 'daemon-1'
        result = {'global': conf}
        for kind in ('arbiter', 'scheduler', 'poller', 'reactionner', 'receiver'):
            result[kind + 's'] = {0: {
                'name': kind + '-1', 'address': '192.0.2.1', 'port': 7770, 'active': True,
                'use_ssl': False, 'hard_ssl_name_check': False, 'timeout': 3, 'push_flavor': 1,
                'data_timeout': 120, 'instance_id': 0, 'conf': PASSWORD, 'hosts': []}}
        return result

    def test_new_configuration(self):
        for (cls, name) in ((Broker, 'broker_name'), (Reactionner, 'reactionner_name'),
                            (Receiver, 'receiver_name')):
            with self.subTest(daemon=cls.__name__), \
                    mock.patch.object(cls, 'pynag_con_init', mock.Mock()):
                del self.records.lines[:]
                daemon = cls('', False, False, False, '')
                daemon.aggressive_memory_management = False
                daemon.modules_manager = mock.Mock(instances=[])
                # The second time, the links also hold what the daemons gave
                for _ in range(2):
                    daemon.new_conf = self.get_conf(name)
                    daemon.setup_new_conf()
                    daemon.schedulers[0]['broks'] = [PASSWORD]
                    daemon.schedulers[0]['wait_homerun'] = [PASSWORD]
                text = self.records.text()
                self.assertNotIn(PASSWORD, text)
                self.assertIn('Sending us a configuration: 1 arbiters, 1 schedulers', text)
                if cls is not Receiver:
                    self.assertIn('We have our schedulers: scheduler-1 (http://192.0.2.1:7770/)',
                                  text)

    def test_command_that_cannot_be_launched(self):
        for command in ('/nonexistent/check_it -p ' + PASSWORD,
                        '/nonexistent/check_it -p "' + PASSWORD + '\0"'):
            with self.subTest(command=command):
                del self.records.lines[:]
                a = Action()
                a.id, a.command, a.env, a.timeout = 12, command, {}, 5
                a.execute()
                self.assertEqual('done', a.status)
                self.assertNotIn(PASSWORD, self.records.text(logging.INFO))
                self.assertIn('the action 12', self.records.text(logging.ERROR))
                if '\0' not in command:
                    self.assertIn('/nonexistent/check_it', self.records.text(logging.ERROR))
                    self.assertIn(PASSWORD, self.records.text())

    def test_too_many_open_files(self):
        worker = Worker(1, None, None, 1)
        a = Action()
        a.id, a.command, a.env, a.timeout, a.status = 13, 'check -p ' + PASSWORD, {}, 5, 'queue'
        worker.checks = [a]
        with mock.patch('shinken.action.subprocess.Popen',
                        side_effect=OSError(24, 'Too many open files')):
            # It tries again later, then gives up
            worker.launch_new_checks()
            self.assertFalse(worker.i_am_dying)
            with mock.patch('shinken.worker.MAX_SHORTAGE', 0):
                worker.last_try -= 1
                worker.launch_new_checks()
        self.assertTrue(worker.i_am_dying)
        self.assertIn('Too many open files, action 13', self.records.text())
        self.assertNotIn(PASSWORD, self.records.text(logging.INFO))


if __name__ == '__main__':
    unittest.main()
