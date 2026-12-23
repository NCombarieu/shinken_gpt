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
import os
import shutil
import tempfile
from shinken_test import *


class TestNotifMacros(ShinkenTest):

    def setUp(self):
        self.setup_with_file('etc/shinken_notif_macros.cfg')

    def test_notif_macro(self):
        #
        # Config is not correct because of a wrong relative path
        # in the main config file
        #
        print("Get the hosts and services")
        #now = time.time()
        host = self.sched.hosts.find_by_name("test_host_0")
        host.checks_in_progress = []
        host.act_depend_of = []  # ignore the router
        router = self.sched.hosts.find_by_name("test_router_0")
        router.checks_in_progress = []
        router.act_depend_of = []  # ignore the router
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        svc.checks_in_progress = []
        svc.act_depend_of = []  # no hostchecks on critical checkresults
        self.scheduler_loop(2, [[host, 0, 'UP | value1=1 value2=2'], [router, 0, 'UP | rtt=10'], [svc, 2, 'BAD | value1=0 value2=0']])
        # Should got a notif here
        self.assertGreater(len(list(svc.notifications_in_progress.values())), 0)
        #n = svc.notifications_in_progress.values()[0]
        got_notif = False
        r = 'plugins/macros_check.sh "_HOSTADMINEMAIL=" "monemail@masociete.domain" ' \
            '"_HOSTCOMPANYNAME=" "masociete" "_CONTACTTESTC=" "sender@masociete.domain" "toto"'
        for a in self.sched.actions.values():
            print(a.command)
            if a.command == r:
                got_notif = True
        self.assertTrue(got_notif)


# A plugin output is the word of the monitored machine. Run for real, with a
# shell, the notifications of outputs that try to create a file.
class TestHostileOutput(ShinkenTest):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.marker = os.path.join(self.dir, 'marker')
        # The usual test configuration, with the default illegal_macro_output_chars
        etc = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'etc')
        with open(os.path.join(etc, 'shinken_1r_1h_1s.cfg')) as f:
            lines = [re.sub(r'^(cfg_file|resource_file)=', r'\1=%s/' % etc, line) for line in f
                     if not line.startswith('illegal_macro_output_chars')]
        path = os.path.join(self.dir, 'shinken.cfg')
        with open(path, 'w') as f:
            f.writelines(lines)
        self.setup_with_file(path)

    def hostile_outputs(self):
        touch = 'touch %s' % self.marker
        return [
            'CRITICAL ; %s' % touch,
            'CRITICAL & %s &' % touch,
            'CRITICAL \\| %s' % touch,
            'CRITICAL > %s' % self.marker,
            'CRITICAL $(%s)' % touch,
            'CRITICAL `%s`' % touch,
            'CRITICAL DOUBLEDOLLAR(%s)' % touch,
            'CRITICAL "; %s #' % touch,
            "CRITICAL '; %s #" % touch,
            'CRITICAL\nlong\n%s\n' % touch,
            'CRITICAL\nlong "; %s #' % touch,
            'CRITICAL\nlong `%s`' % touch,
            'CRITICAL | time=1;%s' % touch,
            'CRITICAL | time=1;5;%s' % touch,
            'CRITICAL | time=1;5$(%s)' % touch,
        ]

    # Return the notification of this output as a reactionner gets it
    def get_notification(self, svc, output, command_line):
        self.sched.commands.find_by_name('notify-service').command_line = command_line
        self.scheduler_loop(2, [[svc, 2, output]], verbose=False)
        # The first problem gives one notification, always send this one
        for a in self.sched.actions.values():
            if a.is_a == 'notification' and a.contact:
                self.notification = a
        self.notification.status = 'inpoller'
        svc.prepare_notification_for_sending(self.notification)
        return self.notification.copy_shell()

    # Return true if a file was created by the output
    def run_notification(self, svc, output, macros):
        n = self.get_notification(svc, output, 'printf "%%s" %s >%s/mail' % (macros, self.dir))
        n.execute()
        n.process.wait(20)
        # A background command can still have the output open
        while n.status == 'launched':
            n.check_finished(8000)
        self.assertEqual('done', n.status)
        created = os.path.exists(self.marker)
        if created:
            os.unlink(self.marker)
        return created

    def test_hostile_outputs_run_nothing(self):
        svc = self.sched.services.find_srv_by_name_and_hostname("test_host_0", "test_ok_0")
        svc.act_depend_of = []
        svc.host.act_depend_of = []
        self.scheduler_loop(1, [[svc.host, 0, 'UP']], verbose=False)
        names = ('SERVICEOUTPUT', 'LONGSERVICEOUTPUT', 'SERVICEPERFDATA')
        direct = ' '.join('$%s$' % name for name in names)
        ondemand = ' '.join('$%s:test_host_0:test_ok_0$' % name for name in names)
        commands = [quote + macros + quote for macros in (direct, ondemand)
                    for quote in ('"', "'", '')]
        for output in self.hostile_outputs():
            for macros in commands:
                self.assertFalse(self.run_notification(svc, output, macros), (output, macros))

        # The useful part is still in the mail, on several lines if asked to
        self.run_notification(svc, 'CRITICAL | time=1;5;10\nline 1\nline 2', '"%s"' % direct)
        with open(os.path.join(self.dir, 'mail')) as f:
            self.assertEqual('CRITICAL line 1\\nline 2 time=1;5;10', f.read())
        self.run_notification(svc, 'CRITICAL\nline 1\nline 2',
                              '"" | printf "%b" "$LONGSERVICEOUTPUT$"')
        with open(os.path.join(self.dir, 'mail')) as f:
            self.assertEqual('line 1\nline 2', f.read())

        # And this test really tests something: without filter they all work
        MacroResolver().illegal_macro_output_chars = ''
        for output in self.hostile_outputs():
            if 'DOUBLEDOLLAR' not in output:
                self.assertTrue(any(self.run_notification(svc, output, macros)
                                    for macros in commands), output)


if __name__ == '__main__':
    unittest.main()
