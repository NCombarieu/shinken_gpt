#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#     Gabes Jean, naparuba@gmail.com
#     Gerhard Lausser, Gerhard.Lausser@consol.de
#     Gregory Starck, g.starck@gmail.com
#     Hartmut Goebel, h.goebel@goebel-consult.de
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


# This class resolve Macro in commands by looking at the macros list
# in Class of elements. It give a property that call be callable or not.
# It not callable, it's a simple property and replace the macro with the value
# If callable, it's a method that is called to get the value. for example, to
# get the number of service in a host, you call a method to get the
# len(host.services)

import re
import time

from shinken.borg import Borg
from .util import unicode


# In performance data, a ";" is legitimate before a threshold, and a "~" at the
# start of a range: "load=1.2;~:5;@10:20;0". Nothing else can follow them, or
# "load=1.2;rm x" would run "rm x" if the command does not quote the macro.
_NUMBER = r'[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][-+]?\d+)?%?'
_THRESHOLD = r'@?(?:(?:~|{0})?:{0}|(?:~|{0}):|{0})(?=[;\s]|$)'.format(_NUMBER)
_perfdata_end_separator = re.compile(r'(?<!;);+(?=\s|$)')
_perfdata_bad_separator = re.compile(r'(?<!;);+(?!;)(?!%s)' % _THRESHOLD)
_perfdata_bad_tilde = re.compile(r'(?<!;)(?<!;@)~|~(?!:)')


class MacroResolver(Borg):
    """Please Add a Docstring to describe the class here"""

    my_type = 'macroresolver'
    # Global macros
    macros = {
        'TOTALHOSTSUP':         '_get_total_hosts_up',
        'TOTALHOSTSDOWN':       '_get_total_hosts_down',
        'TOTALHOSTSUNREACHABLE': '_get_total_hosts_unreachable',
        'TOTALHOSTSDOWNUNHANDLED': '_get_total_hosts_down_unhandled',
        'TOTALHOSTSUNREACHABLEUNHANDLED': '_get_total_hosts_unreachable_unhandled',
        'TOTALHOSTPROBLEMS':    '_get_total_hosts_problems',
        'TOTALHOSTPROBLEMSUNHANDLED': '_get_total_hosts_problems_unhandled',
        'TOTALSERVICESOK':      '_get_total_service_ok',
        'TOTALSERVICESWARNING': '_get_total_services_warning',
        'TOTALSERVICESCRITICAL': '_get_total_services_critical',
        'TOTALSERVICESUNKNOWN': '_get_total_services_unknown',
        'TOTALSERVICESWARNINGUNHANDLED': '_get_total_services_warning_unhandled',
        'TOTALSERVICESCRITICALUNHANDLED': '_get_total_services_critical_unhandled',
        'TOTALSERVICESUNKNOWNUNHANDLED': '_get_total_services_unknown_unhandled',
        'TOTALSERVICEPROBLEMS': '_get_total_service_problems',
        'TOTALSERVICEPROBLEMSUNHANDLED': '_get_total_service_problems_unhandled',
        'LONGDATETIME':         '_get_long_date_time',
        'SHORTDATETIME':        '_get_short_date_time',
        'DATE':                 '_get_date',
        'TIME':                 '_get_time',
        'TIMET':                '_get_timet',
        'PROCESSSTARTTIME':     '_get_start_time',
        'EVENTSTARTTIME':       '_get_start_time',
    }

    # These macros are written by a plugin or a user, not by the administrator:
    # illegal_macro_output_chars are removed from them.
    output_macros = [
        'HOSTOUTPUT',
        'LONGHOSTOUTPUT',
        'HOSTPERFDATA',
        'LASTHOSTPERFDATA',
        'HOSTACKAUTHOR',
        'HOSTACKAUTHORNAME',
        'HOSTACKAUTHORALIAS',
        'HOSTACKCOMMENT',
        'SERVICEOUTPUT',
        'LONGSERVICEOUTPUT',
        'SERVICEPERFDATA',
        'LASTSERVICEPERFDATA',
        'SERVICEACKAUTHOR',
        'SERVICEACKAUTHORNAME',
        'SERVICEACKAUTHORALIAS',
        'SERVICEACKCOMMENT',
        'NOTIFICATIONAUTHOR',
        'NOTIFICATIONAUTHORNAME',
        'NOTIFICATIONAUTHORALIAS',
        'NOTIFICATIONCOMMENT',
    ]

    # The global macros that are in the environment of the commands. Not the TOTAL*
    # ones: each of them looks at all the hosts or services, for each command.
    env_macros = ['LONGDATETIME', 'SHORTDATETIME', 'DATE', 'TIME', 'TIMET',
                  'PROCESSSTARTTIME', 'EVENTSTARTTIME']

    # When the daemon took its configuration
    start_time = 0

    # Default value of the configuration, also used without init()
    illegal_macro_output_chars = '`~\\$&|\'"<>;'

    # Stands for a "$" that does not delimit a macro ("$$" in a command, or any
    # "$" of an output macro) until all the macros are resolved. A NUL can not
    # be in a command line, so nobody else uses it.
    LITERAL_DOLLAR = '\0'

    # This must be called ONCE. It just put links for elements
    # by scheduler
    def init(self, conf):
        # For searching class and elements for ondemand
        # we need link to types
        self.conf = conf
        self.start_time = int(time.time())
        self.lists_on_demand = []
        self.hosts = conf.hosts
        # For special void host_name handling...
        self.host_class = self.hosts.inner_class
        self.lists_on_demand.append(self.hosts)
        self.services = conf.services
        self.contacts = conf.contacts
        self.lists_on_demand.append(self.contacts)
        self.hostgroups = conf.hostgroups
        self.lists_on_demand.append(self.hostgroups)
        self.commands = conf.commands
        self.servicegroups = conf.servicegroups
        self.lists_on_demand.append(self.servicegroups)
        self.contactgroups = conf.contactgroups
        self.lists_on_demand.append(self.contactgroups)
        self.illegal_macro_output_chars = conf.illegal_macro_output_chars

        # Try cache :)
        # self.cache = {}


    # Return all macros of a string, so cut the $
    # And create a dict with it:
    # val: value, not set here
    # type = type of macro, like class one, or ARGN one
    def _get_macros(self, s):
        # if s in self.cache:
        #    return self.cache[s]

        p = re.compile(r'(\$)')
        elts = p.split(s)
        macros = {}
        in_macro = False
        for elt in elts:
            if elt == '$':
                in_macro = not in_macro
            elif in_macro:
                macros[elt] = {'val': '', 'type': 'unknown'}

        # self.cache[s] = macros
        if '' in macros:
            del macros['']
        return macros

    # Get a value from a property of a element
    # Prop can be a function or a property
    # So we call it or not
    def _get_value_from_element(self, elt, prop):
        try:
            value = getattr(elt, prop)
            if callable(value):
                value = value()
            if isinstance(value, list):
                return self._get_member_names(value)
            return unicode(value)
        except AttributeError as exp:
            # Return no value
            return ''
        except UnicodeError:
            return ''


    # The members of a group, like Nagios: host1,host2 or host1,service1,host2,service2
    def _get_member_names(self, members):
        names = []
        for member in members:
            if hasattr(member, 'service_description'):
                names.append(member.host_name)
            names.append(member.get_name())
        return ','.join(names)


    # For some macros, we need to delete unwanted characters
    def _delete_unwanted_caracters(self, s, but=''):
        for c in self.illegal_macro_output_chars:
            if c not in but:
                s = s.replace(c, '')
        return s

    # Make a value written by a plugin or a user safe in a command line
    def clean_output(self, value, macro=''):
        illegal_chars = self.illegal_macro_output_chars
        # Void on purpose: the administrator wants the raw values
        if not illegal_chars:
            return value
        if macro.endswith('PERFDATA'):
            value = self._delete_unwanted_caracters(value, but=';~')
            if ';' in illegal_chars:
                value = _perfdata_end_separator.sub('', value)
                value = _perfdata_bad_separator.sub(' ', value)
            if '~' in illegal_chars:
                value = _perfdata_bad_tilde.sub('', value)
        else:
            value = self._delete_unwanted_caracters(value)
        # A new line ends a shell command. Like Nagios, write the ones of a long
        # output as a backslash and a n, so that a mail can still have them.
        eol = r'\n' if macro.startswith('LONG') else ' '
        return eol.join(re.split(r'\r\n|\r|\n', value))

    # return a dict with all environment variable came from
    # the macros of the datas object, and from the global ones
    def get_env_macros(self, data):
        env = {}
        for macro in self.env_macros:
            env['NAGIOS_%s' % macro] = self._get_value_from_element(self, self.macros[macro])

        data = list(data)
        if hasattr(self, 'conf') and self.conf not in data:
            data.append(self.conf)
        for o in data:
            cls = o.__class__
            macros = cls.macros
            for macro in macros:
                if macro.startswith("USER"):
                    break

                prop = macros[macro]
                value = self._get_value_from_element(o, prop)
                env['NAGIOS_%s' % macro] = value
            if hasattr(o, 'customs'):
                # make NAGIOS__HOSTMACADDR from _MACADDR
                for cmacro in o.customs:
                    new_env_name = 'NAGIOS__' + o.__class__.__name__.upper() + cmacro[1:].upper()
                    env[new_env_name] = o.customs[cmacro]

        # A plugin can write a NUL, but a process with one in its environment can
        # not be launched
        return {name: value.replace('\0', '') if isinstance(value, str) else value
                for (name, value) in env.items()}

    # This function will look at elements in data (and args if it filled)
    # to replace the macros in c_line with real value.
    def resolve_simple_macros_in_string(self, c_line, data, args=None):
        return self.resolve_text(c_line, data, args, clean_outputs=True).strip()

    # Same thing for a text that is only displayed: nothing is removed from the
    # output macros if clean_outputs is False.
    def resolve_text(self, c_line, data, args=None, clean_outputs=False):
        # Now we prepare the classes for looking at the class.macros. Do not change
        # the list of the caller.
        data = list(data)
        data.append(self)  # For getting global MACROS
        if hasattr(self, 'conf'):
            data.append(self.conf)  # For USERN macros
        clss = [d.__class__ for d in data]

        # we should do some loops for nested macros
        # like $USER1$ hiding like a ninja in a $ARG2$ Macro. And if
        # $USER1$ is pointing to $USER34$ etc etc, we should loop
        # until we reach the bottom. So the last loop is when we do
        # not still have macros :)
        still_got_macros = True
        nb_loop = 0
        while still_got_macros:
            nb_loop += 1
            # Ok, we want the macros in the command line
            macros = self._get_macros(c_line)

            # We can get out if we do not have macros this loop
            still_got_macros = (len(macros) != 0)
            # print "Still go macros:", still_got_macros

            # Put in the macros the type of macro for all macros
            self._get_type_of_macro(macros, clss)
            # Now we get values from elements
            for macro in macros:
                # If type ARGN, look at ARGN cutting
                if macros[macro]['type'] == 'ARGN' and args is not None:
                    macros[macro]['val'] = self._resolve_argn(macro, args)
                    macros[macro]['type'] = 'resolved'
                # If class, get value from properties
                if macros[macro]['type'] == 'class':
                    cls = macros[macro]['class']
                    for elt in data:
                        if elt is not None and elt.__class__ == cls:
                            macros[macro]['val'] = self._get_macro_value(elt, macro, clean_outputs)
                if macros[macro]['type'] == 'CUSTOM':
                    cls_type = macros[macro]['class']
                    val = None
                    for elt in data:
                        if elt is not None and elt.__class__.my_type.upper() == cls_type:
                            val = self._get_custom_value(elt, macro)
                    if val is not None:
                        macros[macro]['val'] = val
                    elif ':' in macro:
                        # $_HOSTFOO:srv-1$ is the custom variable FOO of the
                        # host srv-1
                        macros[macro]['type'] = 'ONDEMAND'
                if macros[macro]['type'] == 'ONDEMAND':
                    macros[macro]['val'] = self._resolve_ondemand(macro, data, clean_outputs)

            # We resolved all we can, now replace the macro in the command call
            for macro in macros:
                c_line = c_line.replace('$' + macro + '$', macros[macro]['val'])

            # A $$ means we want a $, it's not a macro!
            c_line = c_line.replace("$$", self.LITERAL_DOLLAR)

            if nb_loop > 32:  # too much loop, we exit
                still_got_macros = False

        return c_line.replace(self.LITERAL_DOLLAR, "$")

    # Resolve a command with macro by looking at data classes.macros
    # And get macro from item properties.
    def resolve_command(self, com, data):
        c_line = com.command.command_line
        return self.resolve_simple_macros_in_string(c_line, data, args=com.args)

    # For all Macros in macros, set the type by looking at the
    # MACRO name (ARGN? -> argn_type,
    # HOSTBLABLA -> class one and set Host in class)
    # _HOSTTOTO -> HOST CUSTOM MACRO TOTO
    # $SERVICESTATEID:srv-1:Load$ -> MACRO SERVICESTATEID of
    # the service Load of host srv-1
    def _get_type_of_macro(self, macros, clss):
        for macro in macros:
            # ARGN Macros
            if re.match(r'ARG\d', macro):
                macros[macro]['type'] = 'ARGN'
                continue
            # USERN macros
            # are managed in the Config class, so no
            # need to look that here
            elif re.match(r'_HOST\w', macro):
                macros[macro]['type'] = 'CUSTOM'
                macros[macro]['class'] = 'HOST'
                continue
            elif re.match(r'_SERVICE\w', macro):
                macros[macro]['type'] = 'CUSTOM'
                macros[macro]['class'] = 'SERVICE'
                # value of macro: re.split('_HOST', '_HOSTMAC_ADDRESS')[1]
                continue
            elif re.match(r'_CONTACT\w', macro):
                macros[macro]['type'] = 'CUSTOM'
                macros[macro]['class'] = 'CONTACT'
                continue
            # On demand macro
            elif len(macro.split(':')) > 1:
                macros[macro]['type'] = 'ONDEMAND'
                continue
            # OK, classical macro...
            for cls in clss:
                if macro in cls.macros:
                    macros[macro]['type'] = 'class'
                    macros[macro]['class'] = cls
                    continue

    # Resolve MACROS for the ARGN
    def _resolve_argn(self, macro, args):
        # first, get the number of args
        id = None
        r = re.search(r'ARG(?P<id>\d+)', macro)
        if r is not None:
            id = int(r.group('id')) - 1
            # The first one is $ARG1$, and args[-1] would be the last one
            if id < 0:
                return ''
            try:
                return args[id]
            except IndexError:
                return ''

    # Get the value of a custom macro like _HOSTMAC_ADDRESS from an element, or
    # None if this element does not have it.
    def _get_custom_value(self, elt, macro):
        # Beware : only cut the first _HOST value, so the macro name can have it on it..
        custom_name = '_' + macro[len('_' + elt.__class__.my_type):].upper()
        # The first active macromodulation that has it wins over the element
        for mm in getattr(elt, 'macromodulations', []):
            if custom_name in mm.customs and mm.is_active():
                return mm.customs[custom_name]
        return elt.customs.get(custom_name)

    # Get the value of a macro like HOSTSTATE or _HOSTMAC_ADDRESS from an
    # element. A macro that this element does not know is void.
    def _get_macro_value(self, elt, macro, clean_outputs=True):
        cls = elt.__class__
        if self._is_custom_macro_of(cls, macro):
            return self._get_custom_value(elt, macro) or ''
        if macro not in cls.macros:
            return ''
        value = self._get_value_from_element(elt, cls.macros[macro])
        # An 'output' macro is written by a plugin or a user: delete all special
        # characters that can be dangerous, and never look for macros in it.
        if macro in self.output_macros:
            if clean_outputs:
                value = self.clean_output(value, macro)
            value = value.replace(self.LITERAL_DOLLAR, '').replace('$', self.LITERAL_DOLLAR)
        return value

    def _is_custom_macro_of(self, cls, macro):
        return re.match(r'_%s\w' % cls.my_type.upper(), macro) is not None

    # Resolve on-demand macro, quite hard in fact
    def _resolve_ondemand(self, macro, data, clean_outputs=True):
        # Without init() we do not know the other elements
        if not hasattr(self, 'conf'):
            return ''
        elts = macro.split(':')
        macro_name = elts[0]
        elt_name = elts[1]
        # The name can be void, so it's the host in data that is important.
        # We use our self.host_class to find the host in the data :)
        if elt_name == '':
            for elt in data:
                if elt is not None and elt.__class__ == self.host_class:
                    elt_name = elt.host_name
        # Len 3 == service, 2 = all others types...
        if len(elts) == 3:
            s = self.services.find_srv_by_name_and_hostname(elt_name, elts[2])
            return '' if s is None else self._get_macro_value(s, macro_name, clean_outputs)
        for items in self.lists_on_demand:
            cls = items.inner_class
            # We search our type by looking at the macro
            if macro_name in cls.macros or self._is_custom_macro_of(cls, macro_name):
                i = items.find_by_name(elt_name)
                if i is not None:
                    return self._get_macro_value(i, macro_name, clean_outputs)
        return ''


    # Get Fri 15 May 11:42:39 CEST 2009
    def _get_long_date_time(self):
        return time.strftime("%a %d %b %H:%M:%S %Z %Y")


    # Get 10-13-2000 00:30:28
    def _get_short_date_time(self):
        return time.strftime("%d-%m-%Y %H:%M:%S")


    # Get 10-13-2000
    def _get_date(self):
        return time.strftime("%d-%m-%Y")


    # Get 00:30:28
    def _get_time(self):
        return time.strftime("%H:%M:%S")


    # Get epoch time
    def _get_timet(self):
        return str(int(time.time()))

    # Does nobody take care of this problem?
    def _is_unhandled(self, elt):
        return not (elt.problem_has_been_acknowledged or elt.scheduled_downtime_depth > 0 or
                    (elt.my_type == 'service' and elt.host.scheduled_downtime_depth > 0))

    def _get_total_unhandled(self, elts, state):
        return len([e for e in elts if e.state == state and self._is_unhandled(e)])

    def _get_total_problems_unhandled(self, elts):
        return len([e for e in elts if e.is_problem and self._is_unhandled(e)])

    def _get_total_hosts_up(self):
        return len([h for h in self.hosts if h.state == 'UP'])

    def _get_total_hosts_down(self):
        return len([h for h in self.hosts if h.state == 'DOWN'])

    def _get_total_hosts_unreachable(self):
        return len([h for h in self.hosts if h.state == 'UNREACHABLE'])

    def _get_total_hosts_down_unhandled(self):
        return self._get_total_unhandled(self.hosts, 'DOWN')

    def _get_total_hosts_unreachable_unhandled(self):
        return self._get_total_unhandled(self.hosts, 'UNREACHABLE')

    def _get_total_hosts_problems(self):
        return len([h for h in self.hosts if h.is_problem])

    def _get_total_hosts_problems_unhandled(self):
        return self._get_total_problems_unhandled(self.hosts)

    def _get_total_service_ok(self):
        return len([s for s in self.services if s.state == 'OK'])

    def _get_total_services_warning(self):
        return len([s for s in self.services if s.state == 'WARNING'])

    def _get_total_services_critical(self):
        return len([s for s in self.services if s.state == 'CRITICAL'])

    def _get_total_services_unknown(self):
        return len([s for s in self.services if s.state == 'UNKNOWN'])

    def _get_total_services_warning_unhandled(self):
        return self._get_total_unhandled(self.services, 'WARNING')

    def _get_total_services_critical_unhandled(self):
        return self._get_total_unhandled(self.services, 'CRITICAL')

    def _get_total_services_unknown_unhandled(self):
        return self._get_total_unhandled(self.services, 'UNKNOWN')

    def _get_total_service_problems(self):
        return len([s for s in self.services if s.is_problem])

    def _get_total_service_problems_unhandled(self):
        return self._get_total_problems_unhandled(self.services)

    # Nagios starts again at each reload. The scheduler daemon goes on, and only its
    # configuration is new: like program_start in Livestatus.
    def _get_start_time(self):
        return self.start_time
