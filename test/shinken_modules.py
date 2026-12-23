#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Livestatus test harness: a scheduler, its broks and a Livestatus module.

The module runs in the test process, without any socket: a test drives the
scheduler with ``checks()`` and asks questions with ``ask()``.
"""

import copy
import json
import os
import shutil
import sys
import tempfile

from shinken_test import ShinkenTest, time_hacker

from shinken.comment import Comment
from shinken.log import logger
from shinken.misc.datamanager import datamgr
from shinken.modulesmanager import ModulesManager
from shinken.objects.module import Module

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES_DIR = os.path.join(REPO, 'modules')
if MODULES_DIR not in sys.path:
    sys.path.append(MODULES_DIR)

import livestatus.module as livestatus_mod  # noqa: E402
from livestatus.livestatus_response import LiveStatusListResponse  # noqa: E402

BROKER = 'Default-Broker'


def flatten(output):
    """Text of an answer, whatever its parts are (str, bytes, generators)."""
    if isinstance(output, (str, bytes)):
        output = [output]
    return ''.join(part.decode('utf-8') if isinstance(part, bytes) else part for part in output)


class LivestatusTest(ShinkenTest):
    """Base class of the Livestatus suites."""

    config = 'etc/shinken_1r_1h_1s.cfg'
    module_params = {}
    query_cache = False
    runTest = None  # the base classes hold no test

    def setUp(self):
        # Each scheduler loop moves the clock of the tests, not the one of the
        # logger (Python 3.13): start again from the real time.
        time_hacker.my_offset = 0
        self.setup_with_file(self.config)
        Comment.id = 1
        self.tmpdir = tempfile.mkdtemp()
        self.init_livestatus()
        self.send_initial_broks()
        # Exit codes 1 and 2 of host checks both mean DOWN.
        for host in self.sched.hosts:
            host.__class__.use_aggressive_host_checking = 1
            break

    def tearDown(self):
        self.livestatus_broker.db.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def init_livestatus(self):
        store = Module({'module_name': 'LogStore', 'module_type': 'logstore_sqlite',
                        'use_aggressive_sql': '0',
                        'database_file': os.path.join(self.tmpdir, 'livelogs.db'),
                        'archive_path': os.path.join(self.tmpdir, 'archives')})
        params = {'module_name': 'LiveStatus', 'module_type': 'livestatus', 'name': 'test',
                  'host': '127.0.0.1', 'pnp_path': os.path.join(self.tmpdir, 'pnp')}
        params.update(self.module_params)
        modconf = Module(params)
        modconf.modules = [store]
        modconf.properties = livestatus_mod.properties.copy()

        broker = self.livestatus_broker = livestatus_mod.LiveStatus_broker(modconf)
        broker.create_queues()
        broker.log = logger
        broker.modules_manager = ModulesManager('livestatus', MODULES_DIR, [])
        broker.modules_manager.set_modules(broker.modules)
        broker.modules_manager.load_and_init()
        broker.setup_logstore()
        broker.datamgr = datamgr
        datamgr.load(broker.rg)
        broker.query_cache = livestatus_mod.LiveStatusQueryCache()
        if not self.query_cache:
            broker.query_cache.disable()
        broker.rg.register_cache(broker.query_cache)
        broker.init()
        broker.livestatus = livestatus_mod.LiveStatus(
            datamgr, broker.query_cache, broker.db, broker.pnp_path, broker.from_q)
        broker.open_logstore()
        self.rg = broker.rg

    def send_initial_broks(self):
        """Send the whole scheduler configuration, like after a reload."""
        self.sched.conf.skip_initial_broks = False
        self.sched.brokers[BROKER] = {'broks': [], 'has_full_broks': False}
        self.sched.fill_initial_broks(BROKER)
        self.update_broker()

    def pop_broks(self):
        broks = sorted(self.sched.brokers[BROKER]['broks'], key=lambda brok: brok.id)
        self.sched.brokers[BROKER]['broks'] = []
        return broks

    def update_broker(self, dodeepcopy=False):
        """Give the pending scheduler broks to the module, oldest first."""
        for brok in self.pop_broks():
            self.livestatus_broker.manage_brok(copy.deepcopy(brok) if dodeepcopy else brok)

    def checks(self, count, *results):
        """Run ``count`` checks: results are (item, exit status, output)."""
        self.scheduler_loop(count, [list(result) for result in results], verbose=False)
        self.update_broker()

    def all_up(self):
        """One good check of every host and service."""
        self.checks(1, *([(host, 0, 'UP') for host in self.sched.hosts] +
                         [(service, 0, 'OK') for service in self.sched.services]))

    def command(self, line):
        self.sched.run_external_command(line)

    def find_host(self, name):
        return self.sched.hosts.find_by_name(name)

    def find_service(self, host_name, description):
        return self.sched.services.find_srv_by_name_and_hostname(host_name, description)

    def ask(self, request):
        """Answer of the module, as text."""
        output, _ = self.livestatus_broker.livestatus.handle_request(request)
        return flatten(output)

    def rows(self, request):
        """Rows of the answer of a request without OutputFormat."""
        return json.loads(self.ask(request.rstrip('\n') + '\nOutputFormat: json\n'))

    def assertLines(self, expected, text):
        """Same lines and same members in the list cells, in any order."""
        def normalize(lines):
            return sorted([[sorted(cell.split(',')) for cell in line.split(';')]
                           for line in lines.rstrip('\n').split('\n')])
        self.assertEqual(normalize(expected), normalize(text))


def independent_checks(*items):
    """Let the checks of these items ignore the state of their parents."""
    for item in items:
        item.checks_in_progress = []
        item.act_depend_of = []


def write_big_config(directory, routers=2, hosts=20, services=10):
    """Write a configuration with many hosts and return the main file.

    It has the same shape as the 5r_100h_2000s configuration of the original
    module: numbered routers, hosts and services, everybody in one of five
    numbered groups and in a group named after its kind; the last two hosts and
    the services 00 of these hosts are also in the group ``test``.
    """
    kinds = ('ok', 'random', 'ok', 'critical', 'ok', 'warning', 'ok', 'flap', 'unknown', 'pending')
    config = [
        'define contact{\n contact_name test_contact\n alias test_contact_alias\n'
        ' service_notification_period 24x7\n host_notification_period 24x7\n'
        ' service_notification_options w,u,c,r\n host_notification_options d,r\n'
        ' service_notification_commands notify\n host_notification_commands notify\n}',
        'define contactgroup{\n contactgroup_name test_contact\n members test_contact\n}',
        'define command{\n command_name notify\n command_line /bin/true\n}',
        'define command{\n command_name check\n command_line /bin/true $ARG1$\n}',
        'define timeperiod{\n timeperiod_name 24x7\n alias Always\n' + ''.join(
            ' %s 00:00-24:00\n' % day for day in ('sunday', 'monday', 'tuesday', 'wednesday',
                                                  'thursday', 'friday', 'saturday')) + '}',
        'define host{\n name generic-host\n register 0\n contact_groups test_contact\n'
        ' check_command check!up\n check_interval 1\n retry_interval 1\n max_check_attempts 5\n'
        ' check_period 24x7\n notification_period 24x7\n notification_interval 0\n}',
        'define service{\n name generic-service\n register 0\n contact_groups test_contact\n'
        ' check_command check!ok\n check_interval 1\n retry_interval 1\n max_check_attempts 3\n'
        ' check_period 24x7\n notification_period 24x7\n notification_interval 0\n}',
    ]
    numbered = ['%02d' % number for number in range(1, 6)]
    for number in numbered:
        for kind in ('hostgroup', 'servicegroup'):
            config.append('define %s{\n %s_name %s_%s\n alias %s_alias_%s\n}'
                          % (kind, kind, kind, number, kind, number))
    config.append('define hostgroup{\n hostgroup_name router\n alias All Router Hosts\n}')
    config.append('define hostgroup{\n hostgroup_name up\n alias All Up Hosts\n}')
    config.append('define hostgroup{\n hostgroup_name test\n alias test\n}')
    for kind in sorted(set(kinds)) + ['test']:
        config.append('define servicegroup{\n servicegroup_name %s\n alias All %s\n}'
                      % (kind, kind))
    for router in range(routers):
        config.append('define host{\n use generic-host\n host_name test_router_%d\n'
                      ' address 127.1.%d.1\n display_name display_router_%d\n'
                      ' hostgroups router\n}' % (router, router, router))
    for host in range(hosts):
        config.append('define host{\n use generic-host\n host_name test_host_%03d\n'
                      ' alias up_%03d\n address 127.0.%d.%d\n parents test_router_%d\n'
                      ' hostgroups hostgroup_%s,up%s\n}' % (
                          host, host, host // 250, host % 250 + 1, host % routers,
                          numbered[host % 5], ',test' if host >= hosts - 2 else ''))
        for service in range(services):
            kind = kinds[service % len(kinds)]
            config.append('define service{\n use generic-service\n host_name test_host_%03d\n'
                          ' service_description test_%s_%02d\n display_name display_%s_%02d\n'
                          ' servicegroups servicegroup_%s,%s%s\n}' % (
                              host, kind, service, kind, service, numbered[service % 5], kind,
                              ',test' if host >= hosts - 2 and service == 0 else ''))
    objects = os.path.join(directory, 'objects.cfg')
    with open(objects, 'w') as cfg:
        cfg.write('\n'.join(config) + '\n')
    main = os.path.join(directory, 'shinken.cfg')
    with open(main, 'w') as cfg:
        cfg.write('cfg_file=objects.cfg\naccept_passive_service_checks=1\n'
                  'execute_host_checks=1\nexecute_service_checks=1\ninterval_length=60\n'
                  'enable_problem_impacts_states_change=1\nno_event_handlers_during_downtimes=0\n')
    return main


class BigLivestatusTest(LivestatusTest):
    """Suite on a big configuration, loaded once for all the tests of the class.

    The tests must not depend on the state that another one leaves.
    """

    size = {}

    @classmethod
    def setUpClass(cls):
        cls.config_dir = tempfile.mkdtemp()
        cls.config = write_big_config(cls.config_dir, **cls.size)
        cls.shared = cls('setUp')
        LivestatusTest.setUp(cls.shared)

    @classmethod
    def tearDownClass(cls):
        LivestatusTest.tearDown(cls.shared)
        shutil.rmtree(cls.config_dir, ignore_errors=True)

    def setUp(self):
        time_hacker.set_my_time()
        self.__dict__.update((name, value) for name, value in self.shared.__dict__.items()
                             if name in ('conf', 'sched', 'livestatus_broker', 'rg', 'tmpdir',
                                         'log', 'broks', 'me', 'external_command_dispatcher'))
        datamgr.load(self.rg)
        self.all_up()

    def tearDown(self):
        pass


__all__ = ['BigLivestatusTest', 'LiveStatusListResponse', 'LivestatusTest', 'MODULES_DIR',
           'flatten', 'independent_checks', 'livestatus_mod', 'write_big_config']
