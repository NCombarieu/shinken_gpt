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
from shinken.eventhandler import EventHandler
from shinken.macroresolver import MacroResolver
from shinken.commandcall import CommandCall
from shinken.objects import Command
from shinken.objects.host import Host
from shinken.objects.service import Service
from shinken.acknowledge import Acknowledge


class TestMacroResolver(ShinkenTest):
    # setUp is inherited from ShinkenTest

    def setUp(self):
        self.setup_with_file('etc/shinken_macroresolver.cfg')
                

    def get_mr(self):
        mr = MacroResolver()
        mr.init(self.conf)
        return mr

    def get_hst_svc(self):
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        hst = self.sched.hosts.find_by_name("test_host_0")
        return (svc, hst)

    # The commands of a detailed e-mail accept two spellings: one is void
    def test_shipped_detailed_email_commands(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        for (elt, name) in ((hst, 'host'), (svc, 'service')):
            with open('../etc/commands/detailled-%s-by-email.cfg' % name) as handle:
                line = re.search(r'command_line +(.*)', handle.read()).group(1)
            data = elt.get_data_for_checks()
            for (customs, description) in (({'_DETAILLEDDESC': 'the  front web'}, 'the  front web'),
                                           ({'_DETAILLEDESC': 'it costs 5'}, 'it costs 5'),
                                           ({}, '')):
                for macro in ('_DETAILLEDDESC', '_DETAILLEDESC'):
                    elt.customs.pop(macro, None)
                elt.customs.update(customs)
                resolved = mr.resolve_simple_macros_in_string(line, data)
                self.assertIn(' -d "%s" -i ' % description, resolved)

    def test_resolv_simple(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = svc.get_data_for_checks()
        com = mr.resolve_command(svc.check_command, data)
        print(com)
        self.assertEqual("plugins/test_servicecheck.pl --type=ok --failchance=5% --previous-state=PENDING --state-duration=0 --total-critical-on-host=0 --total-warning-on-host=0 --hostname test_host_0 --servicedesc test_ok_0 --custom custvalue", com)


    # Here call with a special macro TOTALHOSTSUP
    # but call it as arg. So will need 2 pass in macro resolver
    # at last to resolv it.
    def test_special_macros(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = svc.get_data_for_checks()
        hst.state = 'UP'
        dummy_call = "special_macro!$TOTALHOSTSUP$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing 1', com)



    # Here call with a special macro HOSTREALM
    def test_special_macros_realm(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = svc.get_data_for_checks()
        hst.state = 'UP'
        dummy_call = "special_macro!$HOSTREALM$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing Default', com)


    # For output macro we want to delete all illegal macro caracter
    def test_illegal_macro_output_chars(self):
        "$HOSTOUTPUT$, $HOSTPERFDATA$, $HOSTACKAUTHOR$, $HOSTACKCOMMENT$, $SERVICEOUTPUT$, $SERVICEPERFDATA$, $SERVICEACKAUTHOR$, and $SERVICEACKCOMMENT$ "
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = svc.get_data_for_checks()
        illegal_macro_output_chars = self.sched.conf.illegal_macro_output_chars
        print("Illegal macros caracters:", illegal_macro_output_chars)
        hst.output = 'monculcestdupoulet'
        dummy_call = "special_macro!$HOSTOUTPUT$"

        for c in illegal_macro_output_chars:
            hst.output = 'monculcestdupoulet' + c
            cc = CommandCall(self.conf.commands, dummy_call)
            com = mr.resolve_command(cc, data)
            print(com)
            self.assertEqual('plugins/nothing monculcestdupoulet', com)

    def test_env_macros(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = svc.get_data_for_checks()
        data.append(self.conf)

        env = mr.get_env_macros(data)
        print("Env:", env)        
        self.assertNotEqual(env, {})
        self.assertEqual('test_host_0', env['NAGIOS_HOSTNAME'])
        self.assertEqual('0.0', env['NAGIOS_SERVICEPERCENTCHANGE'])
        self.assertEqual('custvalue', env['NAGIOS__SERVICECUSTNAME'])
        self.assertEqual('gnulinux', env['NAGIOS__HOSTOSTYPE'])
        self.assertNotIn('NAGIOS_USER1', env)

    # The ValueError of Popen() would stop the worker
    def test_env_macros_with_a_nul(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        svc.output = 'one\0two'
        svc.customs['_CUSTNAME'] = 'three\0four'
        action = EventHandler('printenv NAGIOS_SERVICEOUTPUT NAGIOS__SERVICECUSTNAME',
                              env=mr.get_env_macros(svc.get_data_for_checks()))
        time_hacker.set_real_time()
        self.addCleanup(time_hacker.set_my_time)
        action.execute()
        for i in range(100):
            if action.status != 'launched':
                break
            time.sleep(0.05)
            action.check_finished(1000000)
        self.assertEqual(['onetwo', 'threefour'], action.output.split())

    # Asked for all the commands, or only for the one of the event handler
    def test_env_macros_of_event_handlers(self):
        self.get_mr()
        (svc, hst) = self.get_hst_svc()
        svc.state, svc.output = 'CRITICAL', 'broken'
        svc.event_handler = svc.snapshot_command = CommandCall(self.conf.commands, 'special_macro')
        svc.event_handler_enabled = svc.snapshot_enabled = True
        svc.snapshot_criteria = ['c']
        self.addCleanup(setattr, svc.__class__, 'enable_environment_macros',
                        svc.__class__.enable_environment_macros)
        for for_all, for_this_command in ((False, False), (True, False), (False, True)):
            svc.__class__.enable_environment_macros = for_all
            svc.event_handler.enable_environment_macros = for_this_command
            svc.last_snapshot = 0
            svc.actions = []
            svc.get_event_handlers()
            svc.get_snapshot()
            self.assertEqual([False, True], [action.is_snapshot for action in svc.actions])
            for action in svc.actions:
                env = action.copy_shell().env  # what a reactionner gets
                if for_all or for_this_command:
                    self.assertEqual('test_host_0', env['NAGIOS_HOSTNAME'])
                    self.assertEqual('broken', env['NAGIOS_SERVICEOUTPUT'])
                else:
                    self.assertEqual({}, env)

    # A check must not cost more when there are more hosts and services
    def test_env_macros_do_not_count_all_the_hosts(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = svc.get_data_for_checks()
        cc = CommandCall(self.conf.commands, "special_macro!$TOTALHOSTSUP$")
        self.assertNotIn('$', mr.resolve_command(cc, data))
        self.assertEqual(svc.get_data_for_checks(), data)

        class NotIterable(object):
            def __iter__(self):
                raise AssertionError('No need to look at all the elements')

        self.addCleanup(mr.init, self.conf)
        mr.hosts = mr.services = NotIterable()
        env = mr.get_env_macros(data)
        self.assertEqual([], [name for name in env if name.startswith('NAGIOS_TOTAL')
                              and not name.startswith('NAGIOS_TOTALHOSTSERVICES')])
        # All the other ones are still here
        self.assertEqual('test_host_0', env['NAGIOS_HOSTNAME'])
        self.assertEqual('test_ok_0', env['NAGIOS_SERVICEDESC'])
        self.assertEqual(self.conf.command_file, env['NAGIOS_COMMANDFILE'])
        self.assertTrue(env['NAGIOS_TIMET'].isdigit())
        for macro in ('LONGDATETIME', 'SHORTDATETIME', 'DATE', 'TIME', 'PROCESSSTARTTIME',
                      'EVENTSTARTTIME', 'PREFIX'):
            self.assertIn('NAGIOS_' + macro, env)


    def test_start_time(self):
        """When the scheduler took its configuration, like program_start in Livestatus"""
        mr = self.get_mr()
        start = int(time.time())
        time.sleep(100)
        for macro in ('PROCESSSTARTTIME', 'EVENTSTARTTIME'):
            self.assertEqual(str(start), mr.resolve_simple_macros_in_string('$%s$' % macro, []))
        mr.init(self.conf)
        self.assertEqual(str(start + 100),
                         mr.resolve_simple_macros_in_string('$PROCESSSTARTTIME$', []))

    def test_resource_file(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = svc.get_data_for_checks()
        dummy_call = "special_macro!$USER1$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        self.assertEqual('plugins/nothing plugins', com)

        dummy_call = "special_macro!$INTERESTINGVARIABLE$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print("CUCU", com)
        self.assertEqual('plugins/nothing interestingvalue', com)

        # Look for multiple = in lines, should split the first
        # and keep others in the macro value
        dummy_call = "special_macro!$ANOTHERVALUE$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print("CUCU", com)
        self.assertEqual('plugins/nothing blabla=toto', com)



    # Look at on demand macros
    def test_ondemand_macros(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = hst.get_data_for_checks()
        hst.state = 'UP'
        svc.state = 'UNKNOWN'

        # Ok sample host call
        dummy_call = "special_macro!$HOSTSTATE:test_host_0$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing UP', com)

        # Call with a void host name, means : myhost
        data = hst.get_data_for_checks()
        dummy_call = "special_macro!$HOSTSTATE:$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing UP', com)

        # Now with a service, for our implicit host state
        data = svc.get_data_for_checks()
        dummy_call = "special_macro!$HOSTSTATE:test_host_0$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing UP', com)
                                                        
                                        
        # Now with a service, for our implicit host state
        data = svc.get_data_for_checks()
        dummy_call = "special_macro!$HOSTSTATE:$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing UP', com)

        # Now prepare another service
        svc2 = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_another_service")
        svc2.output = 'you should not pass'

        # Now call this data from our previous service
        data = svc.get_data_for_checks()
        dummy_call = "special_macro!$SERVICEOUTPUT:test_host_0:test_another_service$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing you should not pass', com)

        # Ok now with a host implicit way
        data = svc.get_data_for_checks()
        dummy_call = "special_macro!$SERVICEOUTPUT::test_another_service$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing you should not pass', com)
                                                
                                                

    # Look at on demand macros
    def test_hostadressX_macros(self):
        mr = self.get_mr()
        (svc, hst) = self.get_hst_svc()
        data = hst.get_data_for_checks()

        # Ok sample host call
        dummy_call = "special_macro!$HOSTADDRESS6$"
        cc = CommandCall(self.conf.commands, dummy_call)
        com = mr.resolve_command(cc, data)
        print(com)
        self.assertEqual('plugins/nothing ::1', com)

        
    def test_longdatetime_macro_is_text(self):
        mr = self.get_mr()
        value = mr._get_long_date_time()
        self.assertIsInstance(value, str)
        self.assertRegex(value, r'\d{4}$')

    # Resolve a string like a command argument, with the data of a check
    def resolve(self, string, item=None):
        if item is None:
            item = self.get_hst_svc()[0]
        cc = CommandCall(self.conf.commands, 'special_macro')
        cc.args = [string]
        com = self.get_mr().resolve_command(cc, item.get_data_for_checks())
        self.assertTrue(com.startswith('plugins/nothing'), com)
        return com[len('plugins/nothing '):]

    def test_unknown_ondemand_macros_are_void(self):
        for macro in ('$FOO:test_host_0:test_ok_0$', '$FOO:test_host_0$', '$FOO:$',
                      '$HOSTSTATE:nohost$', '$SERVICESTATE:test_host_0:nosvc$',
                      '$_HOSTFOO:nohost$', '$_HOSTNOTHING:test_host_0$',
                      '$_HOSTOSTYPE:test_host_0:test_ok_0$', '$A:B:C:D$'):
            self.assertEqual('[]', self.resolve('[%s]' % macro), macro)

    def test_ondemand_custom_macros(self):
        (svc, hst) = self.get_hst_svc()
        router = self.sched.hosts.find_by_name('test_router_0')
        other = self.sched.services.find_srv_by_name_and_hostname(
            'test_host_0', 'test_another_service')
        router.customs['_FOO'] = 'of the router'
        hst.customs['_FOO'] = 'of the host'
        other.customs['_FOO'] = 'of the other service'
        contact = self.sched.contacts.find_by_name('test_contact')
        contact.customs['_PHONE'] = '0123'
        self.assertEqual('of the router', self.resolve('$_HOSTFOO:test_router_0$'))
        self.assertEqual('of the host', self.resolve('$_HOSTFOO:$'))
        self.assertEqual('of the other service',
                         self.resolve('$_SERVICEFOO:test_host_0:test_another_service$'))
        # Also from a host, that is no service at all
        self.assertEqual('of the other service',
                         self.resolve('$_SERVICEFOO::test_another_service$', hst))
        self.assertEqual('0123', self.resolve('$_CONTACTPHONE:test_contact$'))
        # A custom variable with a ":" in its name is still a custom variable
        hst.customs['_FOO:TEST_ROUTER_0'] = 'strange name'
        self.assertEqual('strange name', self.resolve('$_HOSTFOO:test_router_0$'))

    # What a plugin prints is text: a macro in it must not be resolved, or any
    # monitored machine can read the passwords stored in resource macros.
    def test_macros_in_an_output_are_not_resolved(self):
        self.conf.illegal_macro_output_chars = ''
        (svc, hst) = self.get_hst_svc()
        output = '$USER1$ $HOSTNAME$ $ARG1$ $_HOSTOSTYPE$ $HOSTSTATE:test_host_0$ $$ DOUBLEDOLLAR'
        svc.output = hst.output = output
        for macro in ('$SERVICEOUTPUT$', '$HOSTOUTPUT$', '$HOSTOUTPUT:test_host_0$',
                      '$SERVICEOUTPUT:test_host_0:test_ok_0$'):
            self.assertEqual('[%s]' % output, self.resolve('[%s]' % macro), macro)
        self.assertEqual('$HOME plugins $', self.resolve('$$HOME $USER1$ $$'))

    # The resolver must not write itself what it removes from the outputs
    def test_an_output_can_not_forge_a_dollar(self):
        (svc, hst) = self.get_hst_svc()
        for output in ('DOUBLEDOLLAR(id)', '\0(id)', '$(id)', '$$(id)'):
            svc.output = output
            self.assertNotIn('$', self.resolve('$SERVICEOUTPUT$'), output)

    def test_default_illegal_macro_output_chars(self):
        default = Config.properties['illegal_macro_output_chars'].default
        self.assertEqual(set('`~\\$&|\'"<>;'), set(default))

    # Give a dangerous value to all that a plugin or a user can write
    def set_outputs(self, value, perfdata=None):
        (svc, hst) = self.get_hst_svc()
        for item in (svc, hst):
            item.output = item.long_output = value
            item.perf_data = item.last_perf_data = value if perfdata is None else perfdata
            item.acknowledgement = Acknowledge(item, 1, 0, 1, value, value)
        return (svc, hst)

    def output_macros(self):
        res = []
        for macro in MacroResolver.output_macros:
            if macro in Service.macros:
                res += ['$%s$' % macro, '$%s:test_host_0:test_ok_0$' % macro,
                        '$%s::test_ok_0$' % macro]
            elif macro in Host.macros:
                res += ['$%s$' % macro, '$%s:test_host_0$' % macro, '$%s:$' % macro]
        # 8 macros for each class, in 3 forms
        self.assertEqual(48, len(res))
        return res

    def test_all_output_macros_are_cleaned(self):
        self.conf.illegal_macro_output_chars = \
            Config.properties['illegal_macro_output_chars'].default
        self.set_outputs('a`b~c\\d$e&f|g\'h"i<j>k;l m\0n(o)')
        for macro in self.output_macros():
            sep = ' ' if 'PERFDATA' in macro else ''
            self.assertEqual('[abcdefghijk%sl mn(o)]' % sep, self.resolve('[%s]' % macro), macro)

    # A new line is a separator of commands, like ";"
    def test_new_lines_in_output_macros(self):
        self.set_outputs('one\ntwo\r\nthree\rfour')
        for macro in self.output_macros():
            sep = '\\n' if 'LONG' in macro else ' '
            self.assertEqual(sep.join(['one', 'two', 'three', 'four']), self.resolve(macro), macro)

    # The same for the text of a notification
    def test_notification_output_macros_are_cleaned(self):
        (svc, hst) = self.get_hst_svc()
        n = Notification(ref=svc)
        n.author = n.author_name = n.author_alias = n.comment = 'me`$(id)`\n"&'
        data = svc.get_data_for_notifications(self.sched.contacts.find_by_name('test_contact'), n)
        for macro in ('NOTIFICATIONAUTHOR', 'NOTIFICATIONAUTHORNAME', 'NOTIFICATIONAUTHORALIAS',
                      'NOTIFICATIONCOMMENT'):
            self.assertEqual('[me(id) ]', self.get_mr().resolve_simple_macros_in_string(
                '[$%s$]' % macro, data), macro)

    # A macro that points to nothing is silently void
    def test_macros_point_to_an_attribute(self):
        (svc, hst) = self.get_hst_svc()
        contact = self.sched.contacts.find_by_name('test_contact')
        n = Notification(ref=svc, contact=contact)
        # Not in the notifications yet
        n.author = n.author_name = n.author_alias = n.comment = ''
        elts = [svc, hst, contact, n, self.get_mr(), self.sched.conf]
        elts += [list(getattr(self.sched.conf, prop))[0]
                 for prop in ('hostgroups', 'servicegroups', 'contactgroups')]
        elts += [r for r in self.conf.realms]
        for elt in elts:
            for (macro, prop) in elt.__class__.macros.items():
                # A void one is documented as not managed
                if prop:
                    self.assertTrue(hasattr(elt, prop), (elt.__class__, macro, prop))
                    value = self.get_mr()._get_value_from_element(elt, prop)
                    self.assertNotIn(' object at 0x', value, macro)
                    self.assertNotIn('<', value, macro)

    def test_macros_of_the_groups(self):
        (svc, hst) = self.get_hst_svc()
        contact = self.sched.contacts.find_by_name('test_contact')
        n = Notification(ref=svc, contact=contact)
        self.sched.servicegroups.find_by_name('ok').members.sort(
            key=lambda s: s.service_description, reverse=True)
        for (macro, value) in (
                ('HOSTGROUPNAMES', ', '.join(hg.get_name() for hg in hst.hostgroups)),
                ('HOSTGROUPNAME', hst.hostgroups[0].hostgroup_name),
                ('SERVICEGROUPNAMES', ','.join(sg.get_name() for sg in svc.servicegroups)),
                ('SERVICEGROUPNAME', svc.servicegroups[0].servicegroup_name),
                # The first one is written in the contact, the second one in the group
                ('CONTACTGROUPNAMES', 'another_contact_test,test_contact'),
                ('CONTACTGROUPNAME', 'another_contact_test'),
                ('NOTIFICATIONRECIPIENTS', 'test_contact'),
                ('HOSTGROUPMEMBERS:router', 'test_router_0'),
                ('SERVICEGROUPMEMBERS:ok', 'test_host_0,test_ok_0,test_host_0,test_another_service'),
                ('CONTACTGROUPMEMBERS:test_contact', 'test_contact')):
            self.assertNotEqual('', value, macro)
            self.assertEqual(value, self.get_mr().resolve_simple_macros_in_string(
                '$%s$' % macro, svc.get_data_for_notifications(contact, n)), macro)

    def test_total_macros(self):
        def get_totals():
            return tuple(int(self.resolve('$TOTAL%s$' % macro)) for macro in (
                'HOSTSDOWN', 'HOSTSDOWNUNHANDLED', 'HOSTPROBLEMS', 'HOSTPROBLEMSUNHANDLED',
                'SERVICESCRITICAL', 'SERVICESCRITICALUNHANDLED', 'SERVICESWARNINGUNHANDLED',
                'SERVICEPROBLEMS', 'SERVICEPROBLEMSUNHANDLED'))

        (svc, hst) = self.get_hst_svc()
        router = self.sched.hosts.find_by_name('test_router_0')
        svc2 = [s for s in self.sched.services if s is not svc][0]
        self.assertEqual((0,) * 9, get_totals())
        router.state = 'DOWN'
        svc.state = 'CRITICAL'
        svc2.state = 'WARNING'
        router.is_problem = svc.is_problem = svc2.is_problem = True
        self.assertEqual((1, 1, 1, 1, 1, 1, 1, 2, 2), get_totals())
        router.problem_has_been_acknowledged = svc.problem_has_been_acknowledged = True
        self.assertEqual((1, 0, 1, 0, 1, 0, 1, 2, 1), get_totals())
        router.problem_has_been_acknowledged = svc.problem_has_been_acknowledged = False
        router.scheduled_downtime_depth = svc2.scheduled_downtime_depth = 1
        self.assertEqual((1, 0, 1, 0, 1, 1, 0, 2, 1), get_totals())
        # A downtime of the host is also for its services
        svc2.scheduled_downtime_depth = 0
        svc2.host.scheduled_downtime_depth = 1
        self.assertEqual(0, get_totals()[6])

    def test_arg0(self):
        data = self.get_hst_svc()[0].get_data_for_checks()
        self.assertEqual('[][a][b][]', self.get_mr().resolve_simple_macros_in_string(
            '[$ARG0$][$ARG1$][$ARG2$][$ARG3$]', data, args=['a', 'b']))

    # What the administrator wrote is not changed
    def test_custom_macros_of_the_configuration_are_untouched(self):
        (svc, hst) = self.get_hst_svc()
        value = "a & b | c; `d` 'e' \"f\" <g> ~h \\i"
        svc.customs['_FOO'] = hst.customs['_FOO'] = value + ' $USER1$'
        for macro in ('$_SERVICEFOO$', '$_HOSTFOO$', '$_HOSTFOO:test_host_0$'):
            self.assertEqual(value + ' plugins', self.resolve(macro), macro)

    # But a value received from an external command is not from the administrator
    def test_custom_macros_changed_by_a_command_are_cleaned(self):
        (svc, hst) = self.get_hst_svc()
        contact = self.sched.contacts.find_by_name('test_contact')
        now = int(time.time())
        for command in ('CHANGE_CUSTOM_SVC_VAR;test_host_0;test_ok_0',
                        'CHANGE_CUSTOM_HOST_VAR;test_host_0',
                        'CHANGE_CUSTOM_CONTACT_VAR;test_contact'):
            self.sched.run_external_command(
                '[%d] %s;_FOO;a `b` $(c) $USER1$ "d"' % (now, command))
        self.assertEqual('a b (c) USER1 d', contact.customs['_FOO'])
        for macro in ('$_SERVICEFOO$', '$_HOSTFOO$', '$_CONTACTFOO:test_contact$'):
            self.assertEqual('a b (c) USER1 d', self.resolve(macro), macro)

    def test_perfdata_macros_stay_valid(self):
        self.conf.illegal_macro_output_chars = \
            Config.properties['illegal_macro_output_chars'].default
        for (perfdata, expected) in (
                # Valid ones
                ('load=1.2;5;10', None),
                ('load=1.2;5.5;10,5;0;+1e3 b=2', None),
                ('load=1.2;;10;0', None),
                ('/=80%;80%;90% b=-1;-5;-.5', None),
                ('a=1;10:20;@5:10;0;100', None),
                ('a=1;~:10;@~:20;0 b=1;10:;:20', None),
                ("'a b'=1;2", 'a b=1;2'),
                # Useless separators
                ('a=1;2;;;', 'a=1;2'),
                ('a=1;; b=2;3;', 'a=1 b=2;3'),
                # What a separator must not start
                ('a=1;rm x', 'a=1 rm x'),
                ('a=1;5;rm x', 'a=1;5 rm x'),
                ('a=1;7z x', 'a=1 7z x'),
                ('a=1;7;z x', 'a=1;7 z x'),
                ('a=1;7\'z x', 'a=1 7z x'),
                ('a=1;7$z x', 'a=1 7z x'),
                ('a=1;7~z x', 'a=1 7z x'),
                ('a=1;;7z x', 'a=1 7z x'),
                ('a=1;~/x', 'a=1 /x'),
                ('a=1;~x:5', 'a=1 x:5'),
                ('a=1;: x', 'a=1 : x'),
                ('a=1;5:6:7 x', 'a=1 5:6:7 x'),
                ('a=1; rm x', 'a=1 rm x'),
                ('a=1;\nrm x', 'a=1 rm x'),
                ('a=1;5\nrm x', 'a=1;5 rm x'),
                ('a=1;"rm" x', 'a=1 rm x'),
                ('~/x a~b', '/x ab')):
            self.set_outputs('', perfdata)
            if expected is None:
                expected = perfdata
            for macro in ('$SERVICEPERFDATA$', '$LASTSERVICEPERFDATA$', '$HOSTPERFDATA$',
                          '$LASTHOSTPERFDATA$', '$HOSTPERFDATA:test_host_0$',
                          '$SERVICEPERFDATA:test_host_0:test_ok_0$'):
                self.assertEqual(expected, self.resolve(macro), '%s: %r' % (macro, perfdata))

    # A plugin must not be able to keep the scheduler busy
    def test_perfdata_macros_are_fast_to_clean(self):
        mr = self.get_mr()
        mr.illegal_macro_output_chars = Config.properties['illegal_macro_output_chars'].default
        start = time.perf_counter()
        for part in (';', ';~', '~', '1', ';1', '1:', '1;1:1', '@', ';@~:', '1e', ';;1.'):
            mr.clean_output('a=1;' + part * (65536 // len(part)) + 'x', 'HOSTPERFDATA')
        self.assertLess(time.perf_counter() - start, 5)

    # Really void in the configuration: like before, but we say it
    def test_void_illegal_macro_output_chars(self):
        self.assertEqual({'illegal_macro_output_chars': ''},
                         self.conf.clean_params(['illegal_macro_output_chars=']))
        self.conf.load_params(['illegal_macro_output_chars='])
        self.assertEqual('', self.conf.illegal_macro_output_chars)
        self.set_outputs('a;`b`\n"c"')
        for macro in self.output_macros():
            self.assertEqual('a;`b`\n"c"', self.resolve(macro), macro)
        conf = self.dispatcher.conf
        conf.load_params(['illegal_macro_output_chars='])
        with self.assertLogs(logger, 'WARNING') as logs:
            conf.is_correct()
        self.assertTrue(conf.conf_is_correct)
        self.assertEqual(1, len([l for l in logs.output if 'illegal_macro_output_chars' in l]))


if __name__ == '__main__':
    unittest.main()
