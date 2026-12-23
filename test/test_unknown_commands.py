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


if __name__ == '__main__':
    unittest.main()
