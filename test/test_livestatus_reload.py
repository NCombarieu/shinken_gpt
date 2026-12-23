#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Livestatus answers while a scheduler sends its configuration again.

The broker keeps the module alive over the reloads of the arbiter: the clients
must see the old configuration, then the new one, and nothing in between.
"""

import copy
import queue
import threading
import time
import types
from unittest import mock

from shinken_modules import BigLivestatusTest
from shinken_test import unittest

from shinken.brok import Brok

HOSTS = 'GET hosts\nColumns: name num_services\n'
SERVICES = 'GET services\nColumns: host_name description host_state\n'
GROUPS = 'GET hostgroups\nColumns: name members\n'
SERVICEGROUPS = 'GET servicegroups\nColumns: name num_services\n'
CONTACT = 'GET services\nAuthUser: test_contact\nColumns: host_name description\n'
OTHERS = tuple('GET %s\nColumns: name\n' % table
               for table in ('contacts', 'contactgroups', 'commands', 'timeperiods'))
REQUESTS = (HOSTS, SERVICES, GROUPS, SERVICEGROUPS, CONTACT) + OTHERS


class ReloadTest(BigLivestatusTest):

    size = {'routers': 2, 'hosts': 10, 'services': 10}
    generation = 0
    clock = 1000.0

    def setUp(self):
        super(ReloadTest, self).setUp()
        for module in ('regenerator', 'reloadwatch'):
            patch = mock.patch('shinken.misc.%s.time' % module, types.SimpleNamespace(
                time=time.time, monotonic=lambda: ReloadTest.clock))
            patch.start()
            self.addCleanup(patch.stop)
        self.play(self.initial_broks())
        self.addCleanup(self.play, self.initial_broks())

    def later(self, seconds):
        ReloadTest.clock += seconds

    def initial_broks(self):
        """What the scheduler sends after a reload: other ids, same names."""
        ReloadTest.generation += 1

        def new_id(old):
            return '%s-%d' % (old, self.generation)

        self.sched.brokers['reload'] = {'broks': [], 'has_full_broks': False}
        self.sched.conf.skip_initial_broks = False
        self.sched.fill_initial_broks('reload')
        broks = self.sched.brokers.pop('reload')['broks']
        for brok in broks:
            brok.prepare()
            if brok.type in ('initial_host_status', 'initial_service_status'):
                brok.data['id'] = new_id(brok.data['id'])
            elif brok.type in ('initial_hostgroup_status', 'initial_servicegroup_status'):
                brok.data['members'] = [(new_id(old), name) for old, name in brok.data['members']]
        return broks

    def play(self, broks, after_each=lambda: None):
        for brok in broks:
            self.rg.manage_brok(copy.deepcopy(brok))
            after_each()

    def answers(self):
        return {request: sorted([[sorted(cell, key=str) if isinstance(cell, list) else cell
                                  for cell in row] for row in self.rows(request)])
                for request in REQUESTS}


class TestReload(ReloadTest):

    def test_same_answers_after_every_brok(self):
        expected = self.answers()
        self.assertEqual(12, len(expected[HOSTS]))
        self.assertEqual(100, len(expected[SERVICES]))
        self.assertEqual(100, len(expected[CONTACT]))
        self.play(self.initial_broks(),
                  lambda: self.assertEqual(expected, self.answers()))

    def test_clients_during_reloads(self):
        expected = {request: len(self.rows(request)) for request in REQUESTS}
        wrong = []
        stop = threading.Event()

        def client(request):
            while not stop.is_set():
                rows = self.rows(request)
                if len(rows) != expected[request]:
                    wrong.append((request, len(rows)))

        clients = [threading.Thread(target=client, args=(request,)) for request in REQUESTS[:5]]
        for thread in clients:
            thread.start()
        try:
            for _ in range(5):
                self.play(self.initial_broks())
        finally:
            stop.set()
            for thread in clients:
                thread.join(30)
        self.assertEqual([], wrong)

    def test_answer_started_before_a_reload(self):
        output, _ = self.livestatus_broker.livestatus.handle_request(SERVICES)
        parts = iter(output)
        first = next(parts)
        self.play(self.initial_broks())
        self.assertEqual(100, len((first + ''.join(parts)).strip().split('\n')))

    def test_changed_groups(self):
        broks = [brok for brok in self.initial_broks()
                 if brok.data.get('hostgroup_name') != 'hostgroup_05']
        for brok in broks:
            if brok.data.get('hostgroup_name') == 'router':
                brok.data['alias'] = 'New alias'
        self.play(broks)
        aliases = dict(self.rows('GET hostgroups\nColumns: name alias\n'))
        self.assertEqual('New alias', aliases['router'])
        self.assertNotIn('hostgroup_05', aliases)
        self.assertEqual([], self.rows('GET hosts\nFilter: groups >= hostgroup_05\n'))

    def test_renumbered_objects(self):
        # A new object at the beginning of the configuration shifts the others
        for kind, name in (('hostgroup', 'hostgroup_name'), ('servicegroup', 'servicegroup_name'),
                           ('contactgroup', 'contactgroup_name'), ('command', 'command_name'),
                           ('timeperiod', 'timeperiod_name'), ('contact', 'contact_name')):
            with self.subTest(kind=kind):
                request = 'GET %ss\nColumns: name\n' % kind
                names = self.rows(request)
                broks = self.initial_broks()
                same = [brok for brok in broks if brok.type == 'initial_%s_status' % kind]
                new = copy.deepcopy(same[0])
                new.data[name] = 'aaa'
                for brok in same:
                    brok.data['id'] += 1
                broks.insert(broks.index(same[0]), new)
                self.play(broks)
                self.assertEqual(sorted(names + [['aaa']]), sorted(self.rows(request)))

    def test_deleted_objects(self):
        broks = self.initial_broks()
        for kind in ('contact', 'command', 'timeperiod'):
            brok = copy.deepcopy(next(b for b in broks if b.type == 'initial_%s_status' % kind))
            brok.data[kind + '_name'] = 'deleted'
            broks.insert(2, brok)
        self.play(broks)
        requests = ['GET %s\nColumns: name\nFilter: name = deleted\n' % table
                    for table in ('contacts', 'commands', 'timeperiods')]
        for request in requests:
            self.assertEqual([['deleted']], self.rows(request), request)

        broks = self.initial_broks()
        end = next(i for i, brok in enumerate(broks) if brok.type == 'initial_broks_done')
        self.play(broks[:end])
        for request in requests:
            self.assertEqual([['deleted']], self.rows(request), request)
        self.play(broks[end:])
        for request in requests:
            self.assertEqual([], self.rows(request), request)

    def test_tags_are_counted_once(self):
        for host in self.sched.hosts:
            host.tags = ['linux']
        for service in self.sched.services:
            service.tags = ['http']
        self.play(self.initial_broks())
        self.play(self.initial_broks())
        self.assertEqual({'linux': 12}, self.rg.tags)
        self.assertEqual({'http': 100}, self.rg.services_tags)

    def test_updates_are_linked_before_they_are_visible(self):
        seen = []
        update_element = self.rg.update_element

        def spy(element, data):
            seen.append((data['impacts'], data['source_problems']))
            update_element(element, data)

        self.rg.update_element = spy
        self.addCleanup(self.rg.__dict__.pop, 'update_element')
        host = self.find_host('test_host_000')
        host.impacts = [self.find_service('test_host_000', 'test_ok_00')]
        host.source_problems = [self.find_host('test_router_0')]
        self.addCleanup(host.__dict__.update, impacts=[], source_problems=[])
        brok = host.get_update_status_brok()
        brok.prepare()
        self.rg.manage_brok(brok)
        self.assertEqual([([self.rg.services.find_srv_by_name_and_hostname(
            'test_host_000', 'test_ok_00')], [self.rg.hosts.find_by_name('test_router_0')])], seen)

    def test_links_to_a_service_with_a_slash(self):
        names = ['Disk /', 'Disk /var/log', 'HTTP']
        host = self.find_host('test_host_000')
        services = host.services[:3]
        for service, name in zip(services, names):
            self.addCleanup(setattr, service, 'service_description', service.service_description)
            self.addCleanup(setattr, service, 'source_problems', [])
            service.service_description = name
            service.source_problems = [services[0]]
        self.addCleanup(setattr, host, 'impacts', [])
        host.impacts = services
        self.play(self.initial_broks())
        impacts = [[['test_host_000', name] for name in names]]
        request = 'GET hosts\nColumns: impacts\nFilter: name = test_host_000\n'
        self.assertEqual([impacts], self.rows(request))

        self.rg.hosts.find_by_name('test_host_000').impacts = []
        brok = host.get_update_status_brok()
        brok.prepare()
        self.play([brok])
        self.assertEqual([impacts], self.rows(request))
        self.assertEqual([[[['test_host_000', 'Disk /']]]] * 3, self.rows(
            'GET services\nColumns: source_problems\nFilter: host_name = test_host_000\n'
            'Filter: source_problems != \n'))

    def test_ask_all_the_data_after_a_restart(self):
        asked = queue.Queue()
        self.rg.load_external_queue(asked)
        self.addCleanup(self.rg.load_external_queue, None)
        self.addCleanup(self.rg.__dict__.update, asked_data={})

        def ask():
            for instance in (0, 5, 6):  # we have the first one
                brok = Brok('update_program_status', {'instance_id': instance})
                brok.prepare()
                self.play([brok])
            return [asked.get_nowait().get_data()['full_instance_id'] for _ in range(asked.qsize())]

        self.assertEqual([5, 6], ask())
        self.assertEqual([], ask())
        self.later(61)
        self.assertEqual([5, 6], ask())


class TestReloadOfOneInstance(ReloadTest):
    """Two schedulers: the reload of one of them must not disturb the other."""

    def setUp(self):
        super(TestReloadOfOneInstance, self).setUp()
        # The other tests of this class have the same regenerator
        self.addCleanup(self.remove, 1)

    def stream(self, instance, is_mine):
        """What the scheduler of this instance sends."""
        broks = []
        for brok in self.initial_broks():
            brok.data['instance_id'] = instance
            if brok.type not in ('initial_host_status', 'initial_service_status') \
                    or is_mine(brok.data['host_name']) == bool(instance):
                broks.append(brok)
        return broks

    @staticmethod
    def odd(host_name):
        return int(host_name[-1]) % 2 == 1

    def test_reload_of_one_instance(self):
        expected = self.answers()

        def check():
            self.assertEqual(expected, self.answers())

        self.play(self.stream(0, self.odd))
        self.assertEqual(6, len(self.rows(HOSTS)))
        self.play(self.stream(1, self.odd))
        check()
        self.play(self.stream(0, self.odd), check)
        self.play(self.stream(1, self.odd), check)
        self.assertEqual(6, len([h for h in self.rg.hosts if h.instance_id == 1]))

        # The hosts of the instance 0 go to the instance 1 too, then only there
        self.play(self.stream(1, lambda host_name: True), check)
        self.assertEqual({1}, {host.instance_id for host in self.rg.hosts})
        self.play(self.stream(0, lambda host_name: True), check)
        # Every object is linked to the current groups
        for group in self.rg.hostgroups:
            for host in group.members:
                self.assertIn(group, host.hostgroups)
                self.assertIs(host, self.rg.hosts.find_by_name(host.host_name))
        for service in self.rg.services:
            self.assertIs(service.host, self.rg.hosts.find_by_name(service.host_name))
            for group in service.servicegroups:
                self.assertIs(group, self.rg.servicegroups.find_by_name(group.get_name()))

    def stream_without(self, host_name, instance):
        return [brok for brok in self.stream(instance, self.odd)
                if brok.data.get('host_name') != host_name]

    def test_the_schedulers_exchange_their_hosts(self):
        self.play(self.stream(0, self.odd))
        self.play(self.stream(1, self.odd))
        expected = self.answers()

        def check():
            self.assertEqual(expected, self.answers())

        self.later(60)
        for instance in (0, 1):
            self.play(self.stream(instance, lambda name: not self.odd(name)), check)
        for item in list(self.rg.hosts) + list(self.rg.services):
            self.assertEqual(int(not self.odd(item.host_name)), item.instance_id)

    def test_host_deleted_with_two_schedulers(self):
        hosts = 'GET hosts\nColumns: name\nFilter: name = test_host_002\n'
        services = 'GET services\nStats: host_name = test_host_002\n'
        self.play(self.stream(0, self.odd))
        self.play(self.stream(1, self.odd))
        self.later(60)
        # The other scheduler may have it now
        self.play(self.stream_without('test_host_002', 0))
        self.assertEqual([['test_host_002']], self.rows(hosts))
        self.play(self.stream_without('test_host_002', 1))
        self.assertEqual([], self.rows(hosts))
        self.assertEqual([[0]], self.rows(services))

        # But maybe the other one is down
        self.play(self.stream(0, self.odd))
        self.later(60)
        self.play(self.stream_without('test_host_002', 0))
        brok = Brok('update_program_status', {'instance_id': 0})
        brok.prepare()
        self.play([brok])
        self.assertEqual([['test_host_002']], self.rows(hosts))
        self.later(31)
        self.play([brok])
        self.assertEqual([], self.rows(hosts))
        self.assertEqual([[0]], self.rows(services))
        self.assertEqual(2, len(self.rows('GET status\n')))

    def of_instances(self, count, instance, is_mine):
        """The stream of a scheduler, when the arbiter knows this number of them."""
        broks = self.stream(instance, is_mine)
        for brok in broks:
            if brok.type == 'program_status':
                brok.data['nb_instances'] = count
        return broks

    def is_alive(self, instance):
        brok = Brok('update_program_status', {'instance_id': instance})
        brok.prepare()
        self.play([brok])

    def remove(self, instance):
        brok = Brok('clean_all_my_instance_id', {'instance_id': instance, 'removed': True})
        brok.prepare()
        self.play([brok])

    def test_new_scheduler(self):
        """The first one gives a half of its hosts to a scheduler that we do not know yet."""
        def nobody(host_name):
            return False

        self.play(self.of_instances(1, 0, nobody))
        expected = self.answers()
        self.assertEqual(12, len(expected[HOSTS]))

        def check():
            self.assertEqual(expected, self.answers())

        self.later(3600)
        self.play(self.of_instances(2, 0, self.odd), check)
        self.later(2)
        self.is_alive(0)
        self.play(self.of_instances(2, 1, self.odd), check)
        self.assertEqual({'test_host_00%d' % i for i in range(1, 10, 2)} | {'test_router_1'},
                         {host.host_name for host in self.rg.hosts if host.instance_id == 1})
        self.assertEqual({0, 1}, {host.instance_id for host in self.rg.hosts})

        # It never comes: down, or another broker has it
        self.remove(1)
        self.play(self.of_instances(1, 0, nobody))
        self.later(3600)
        self.play(self.of_instances(2, 0, self.odd), check)
        self.later(29)
        self.is_alive(0)
        check()
        self.later(2)
        self.is_alive(0)
        self.assertEqual(6, len(self.rows(HOSTS)))

    def test_deleted_host_with_all_the_schedulers(self):
        """Nobody to wait for: it disappears with the last objects."""
        def nobody(host_name):
            return False

        self.play(self.of_instances(1, 0, nobody))
        self.later(3600)
        self.play([brok for brok in self.of_instances(1, 0, nobody)
                   if brok.data.get('host_name') != 'test_host_002'])
        self.assertEqual(11, len(self.rows(HOSTS)))

    def test_two_reloads_together(self):
        def is_mine(host_name):
            return self.odd(host_name) != (host_name in moved)

        moved = ()
        for instance in (0, 1):
            self.play(self.of_instances(2, instance, is_mine))
        expected = self.answers()

        def check():
            self.assertEqual(expected, self.answers())

        for order, host_name in (((0, 1), 'test_host_002'), ((1, 0), 'test_host_003'),
                                 ((1, 0), 'test_host_002'), ((0, 1), 'test_host_004')):
            with self.subTest(order=order, host_name=host_name):
                self.later(15)
                moved = () if moved else (host_name,)
                for instance in order:
                    self.play(self.of_instances(2, instance, is_mine), check)
                    self.later(1)
                    self.is_alive(0)
                    check()
                for host in self.rg.hosts:
                    self.assertEqual(int(is_mine(host.host_name)), host.instance_id)

        # A host that is really deleted disappears with the last objects
        self.later(5)
        for instance, count in ((0, 12), (1, 11)):
            self.play(self.stream_without('test_host_002', instance))
            self.assertEqual(count, len(self.rows(HOSTS)))

    def test_ids_of_the_other_instance(self):
        """The arbiter numbers all the hosts again, but one scheduler is late, or down."""
        def renumber(broks):
            ids = {}  # of the services, that come after the hosts
            for brok in broks:
                if brok.type == 'initial_hostgroup_status':
                    ids.clear()
                if brok.type in ('initial_host_status', 'initial_service_status'):
                    ids[brok.data['id']] = brok.data['id'] = len(ids)
                elif brok.type == 'initial_servicegroup_status':
                    brok.data['members'] = [(ids.get(old), name)
                                            for old, name in brok.data['members']]
            return broks

        self.play(renumber(self.stream(0, self.odd)))
        self.play(renumber(self.stream(1, self.odd)))
        self.play(self.stream(0, self.odd))
        self.play(self.stream(1, self.odd))
        expected = self.answers()
        for instance in (0, 1, 0):
            self.play(renumber(self.stream(instance, self.odd)))
            self.assertEqual(expected, self.answers())

    def test_late_results_of_the_previous_scheduler(self):
        """A host goes to the scheduler 0, that is the first to have the new configuration."""
        def is_mine(host_name):
            return self.odd(host_name) and host_name != 'test_host_003'

        host = self.find_host('test_host_003')
        service = self.find_service('test_host_003', 'test_ok_00')
        self.play(self.stream(0, self.odd))
        self.play(self.stream(1, self.odd))
        expected = self.answers()
        self.play(self.stream(0, is_mine))
        for item in (host, service):
            for brok in (item.get_check_result_brok(), item.get_next_schedule_brok(),
                         item.get_update_status_brok()):
                with self.subTest(brok=brok.type):
                    brok.instance_id = 1
                    brok.prepare()
                    brok.data['output'] = 'late'
                    self.play([brok])
                    regenerated = self.rg.find_updated(dict(brok.data, instance_id=0))
                    self.assertEqual(0, regenerated.instance_id)
                    self.assertNotEqual('late', regenerated.output)
                    # The current one is listened to
                    brok.data['instance_id'] = 0
                    self.play([brok])
                    self.assertEqual('late', regenerated.output)
                    regenerated.output = ''
        self.play(self.stream(1, is_mine))
        self.assertEqual(expected, self.answers())

    def test_deleted_from_both_instances(self):
        """A shared object is deleted when no instance has it any more."""
        names = {'command': self.rows(OTHERS[2])[0][0], 'hostgroup': 'hostgroup_05'}

        def play_without(kind, instance):
            self.play([brok for brok in self.stream(instance, self.odd)
                       if brok.data.get(kind + '_name') != names[kind]])

        def is_known(kind):
            return [names[kind]] in self.rows('GET %ss\nColumns: name\n' % kind)

        self.play(self.stream(0, self.odd))
        self.play(self.stream(1, self.odd))
        for kind in names:
            for instances in ((0, 1), (1, 0)):
                with self.subTest(kind=kind, instances=instances):
                    play_without(kind, instances[0])
                    self.assertTrue(is_known(kind))
                    play_without(kind, instances[1])
                    self.assertFalse(is_known(kind))
                    self.play(self.stream(0, self.odd))
                    self.assertTrue(is_known(kind))
                    self.play(self.stream(1, self.odd))

    def test_removed_instance(self):
        self.addCleanup(self.play, self.stream(0, lambda host_name: False))
        self.play(self.stream(0, self.odd))
        self.play(self.stream(1, self.odd))
        self.assertEqual(2, len(self.rows('GET status\n')))
        answers = self.answers()

        # Known by the instance 1 only
        broks = self.stream(1, self.odd)
        command = copy.deepcopy(next(b for b in broks if b.type == 'initial_command_status'))
        command.data['command_name'] = 'deleted'
        broks.insert(2, command)
        self.play(broks)
        self.assertIn(['deleted'], self.rows(OTHERS[2]))

        self.remove(7)  # we never had it
        self.assertEqual(12, len(self.rows(HOSTS)))
        # The other scheduler may be about to send its hosts
        self.later(60)
        self.remove(1)
        self.assertEqual(1, len(self.rows('GET status\n')))
        self.assertEqual(12, len(self.rows(HOSTS)))
        self.play(self.stream(0, self.odd))
        self.assertEqual(1, len(self.rows('GET status\n')))
        left = self.answers()
        self.assertEqual([row for row in answers[HOSTS] if not self.odd(row[0])], left[HOSTS])
        self.assertEqual([row for row in answers[SERVICES] if not self.odd(row[0])],
                         left[SERVICES])
        self.assertEqual([[name, [host for host in members if not self.odd(host)]]
                          for name, members in answers[GROUPS]], left[GROUPS])
        for request in OTHERS:
            self.assertEqual(answers[request], left[request])

        # It is back
        self.play(self.stream(1, self.odd))
        self.assertEqual(answers, self.answers())
        self.assertEqual(2, len(self.rows('GET status\n')))


if __name__ == '__main__':
    unittest.main()
