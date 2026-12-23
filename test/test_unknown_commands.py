#!/usr/bin/env python

# A directive names a command that is not defined.

from conf_from_text import BASE, ConfFromText, contacts, unittest

HOST = """
define host{
    use                     gen-host
    host_name               h1
    contacts                c1
    %s
}
define service{
    use                     gen-service
    host_name               h1
    service_description     s1
    contacts                c1
    %s
}
""" + contacts('c1')


class TestUnknownCommands(ConfFromText):

    def test_the_error_names_the_command(self):
        for host, service, messages in (
                ('check_command check_it!secret', '', ("h1: my check_command 'check_it' is",)),
                ('', 'check_command check_it!secret', ("h1/s1: my check_command 'check_it' is",)),
                ('event_handler fix!secret', '', ("h1: my event_handler 'fix' is",)),
                ('', 'event_handler fix!secret', ("h1/s1: my event_handler 'fix' is",))):
            with self.subTest(host=host, service=service):
                self.load(HOST % (host, service))
                self.assert_refused(*messages)
                self.assertNotIn('secret', self.logs())

    def test_a_service_without_check_command(self):
        self.load((HOST % ('', '')).replace('gen-service', 'gen-host'), base=BASE + """
define service{
    name                    gen-host
    register                0
    max_check_attempts      2
    check_period            24x7
    notification_period     24x7
    notification_interval   60
}
""")
        self.assert_refused("h1/s1: I've got no check_command")

    def test_a_service_without_host_keeps_its_name(self):
        self.load(HOST % ('', '') + """
define service{
    use                     gen-service
    service_description     lost
    check_command           check_it
}
""")
        self.assert_refused("lost: my check_command 'check_it' is invalid")
        self.assert_refused('[service::lost] a service has been defined without host_name')

    def test_notification_way(self):
        for kind in ('host', 'service'):
            self.load(HOST % ('', '') + """
define notificationway{
    notificationway_name            other
    service_notification_period     24x7
    host_notification_period        24x7
    service_notification_options    c
    host_notification_options       d
    service_notification_commands   check
    host_notification_commands      check
    %s_notification_commands        send!secret
}
""" % kind)
            self.assert_refused('[notificationway::other]',
                                "the %s_notification_command 'send' is invalid" % kind)
            self.assertNotIn('secret', self.logs())

    def test_check_modulation(self):
        self.load(HOST % ('', '') + """
define checkmodulation{
    checkmodulation_name    night
    check_command           check_it!secret
}
""")
        self.assert_refused('[checkmodulation::night]', "the check_command 'check_it' is invalid")
        self.assertNotIn('secret', self.logs())


class TestUnknownOptionalCommands(ConfFromText):
    """The scheduler died the first time that it used one of them."""

    def run_checks(self, params='', host='', service=''):
        self.load(HOST % (host, service), params)
        self.assert_correct()
        self.host = self.sched.hosts.find_by_name('h1')
        self.service = self.sched.services.find_srv_by_name_and_hostname('h1', 's1')
        self.host.act_depend_of = []
        self.service.act_depend_of = []
        self.scheduler_loop(2, [[self.host, 2, 'down | a=1'], [self.service, 2, 'bad | a=1']])
        self.assertEqual(('DOWN', 'CRITICAL'), (self.host.state, self.service.state))

    def test_commands_of_shinken_cfg(self):
        for prop, option in (('ocsp_command', 'obsess_over_services'),
                             ('ochp_command', 'obsess_over_hosts'),
                             ('host_perfdata_command', 'process_performance_data'),
                             ('service_perfdata_command', 'process_performance_data'),
                             ('global_host_event_handler', 'enable_event_handlers'),
                             ('global_service_event_handler', 'enable_event_handlers')):
            with self.subTest(prop=prop):
                self.run_checks('%s=nothing!secret\n%s=1\n' % (prop, option),
                                'event_handler_enabled 1\n obsess_over_host 1',
                                'event_handler_enabled 1\n obsess_over_service 1')
                self.assertIn("the %s 'nothing' is ignored, it is not a defined command" % prop,
                              self.logs())
                self.assertNotIn('secret', self.logs())

    def test_snapshot_command(self):
        options = ('snapshot_command nothing!secret\n snapshot_enabled 1\n'
                   ' snapshot_period 24x7\n snapshot_criteria ')
        self.run_checks(host=options + 'd', service=options + 'c')
        for name in ('host::h1', 'service::h1/s1'):
            self.assertIn("[%s] the snapshot_command 'nothing' is ignored" % name, self.logs())
        self.assertNotIn('secret', self.logs())

    def test_maintenance_check_command(self):
        for command in ('maintenance_check_command nothing!secret', ''):
            with self.subTest(command=command):
                options = ('%s\n maintenance_checks_enabled 1\n maintenance_check_period 24x7\n'
                           ' maintenance_check_interval 5' % command)
                self.run_checks(host=options, service=options)
                for item in (self.host, self.service):
                    item.schedule_standard_check('maintenance', force=True)
                self.assertEqual(bool(command),
                                 "maintenance_check_command 'nothing' is ignored" in self.logs())
                self.assertIn('maintenance_checks_enabled is ignored without', self.logs())


if __name__ == '__main__':
    unittest.main()
