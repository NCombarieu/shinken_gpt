#!/usr/bin/env python

# A command has a poller_tag or a reactionner_tag, and nobody has it.

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = """
define command{
    command_name            sms
    command_line            /bin/true
    reactionner_tag         sms
}
define command{
    command_name            special
    command_line            /bin/true $ARG1$
    poller_tag              special
}
define poller{
    poller_name             poller-1
    address                 localhost
    port                    7771
    poller_tags             None%s
}
define reactionner{
    reactionner_name        reactionner-1
    address                 localhost
    port                    7769
    reactionner_tags        None%s
}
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

NOTIFICATION_WAY = """
define notificationway{
    notificationway_name            by-sms
    service_notification_period     24x7
    host_notification_period        24x7
    service_notification_options    c
    host_notification_options       d
    service_notification_commands   sms
    host_notification_commands      check
}
define contact{
    contact_name                    c2
    notificationways                by-sms
}
"""

MODULATION = """
define checkmodulation{
    checkmodulation_name    night
    check_command           special
}
"""


class TestCommandsTags(ConfFromText):

    def warnings(self, host='', service='', more='', params='', pollers='', reactionners=''):
        self.load(OBJECTS % (pollers, reactionners, host, service) + more, params)
        self.assert_correct()
        return [line.split('[config] ')[1] for line in self.logs().splitlines()
                if 'got this tag' in line]

    def test_no_reactionner(self):
        for user, args in (
                ("the host 'h1'", {'host': 'event_handler sms'}),
                ("the service 'h1/s1'", {'service': 'snapshot_command sms'}),
                ("the contact 'c2'", {'more': NOTIFICATION_WAY}),
                ('global_host_event_handler', {'params': 'global_host_event_handler=sms\n'}),
                ('service_perfdata_command', {'params': 'service_perfdata_command=sms\n'})):
            with self.subTest(user=user):
                self.assertEqual(
                    ["the command 'sms' of %s has the reactionner_tag sms but no reactionner got "
                     "this tag: it will never be launched" % user], self.warnings(**args))
                self.assertEqual([], self.warnings(reactionners=',sms', **args))

    def test_tag_of_the_object(self):
        # The one of the host also goes to its services
        warning, = self.warnings('reactionner_tag dmz\n event_handler check',
                                 'event_handler check')
        self.assertIn("the command 'check' of the host 'h1' has the reactionner_tag dmz", warning)
        # Nothing to launch
        self.assertEqual([], self.warnings('reactionner_tag dmz'))

    def test_no_poller(self):
        for user, args in (
                ("the host 'h1'", {'host': 'check_command special!secret'}),
                ("the service 'h1/s1'", {'service': 'check_command special!secret'}),
                ("the host 'h1'", {'host': 'checkmodulations night', 'more': MODULATION})):
            with self.subTest(user=user, args=args):
                self.assertEqual(
                    ["the command 'special' of %s has the poller_tag special but no poller got "
                     "this tag: it will never be launched" % user], self.warnings(**args))
                self.assertEqual([], self.warnings(pollers=',special', **args))
        # The tag of the host wins
        self.assertEqual([], self.warnings('check_command special\n poller_tag dmz',
                                           pollers=',dmz'))


if __name__ == '__main__':
    unittest.main()
