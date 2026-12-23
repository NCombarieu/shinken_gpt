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
from shinken.macroresolver import MacroResolver
from shinken.commandcall import CommandCall
from shinken.objects import Command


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


if __name__ == '__main__':
    unittest.main()
