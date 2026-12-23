#!/usr/bin/env python

# A wrong value must give a configuration error that names the object, not a
# traceback nor silence.

from conf_from_text import ConfFromText, contacts, unittest

HOST = """
define host{
    use             gen-host
    host_name       h1
}
"""


class TestContactErrors(ConfFromText):

    def test_correct_contact(self):
        self.load(HOST + contacts('admin'))
        self.assert_correct()

    def test_unknown_notificationway(self):
        self.load("define contact{\n contact_name admin\n notificationways nope\n}\n")
        self.assert_refused('[contact::admin]', "'nope'")

    def test_unknown_period(self):
        self.load("define contact{\n contact_name admin\n host_notification_period nope\n"
                  " service_notification_period 24x7\n host_notification_commands check\n"
                  " service_notification_commands check\n}\n")
        self.assert_refused('admin', 'host_notification_period', "'nope'")

    def test_bad_boolean(self):
        self.load("define contact{\n contact_name admin\n notificationways nw\n"
                  " host_notifications_enabled maybe\n}\n")
        self.assert_refused('[contact::admin]', 'host_notifications_enabled', "'maybe'")

    def test_checkmodulation_without_command(self):
        self.load("define checkmodulation{\n checkmodulation_name cm\n check_command\n}\n")
        self.assert_refused('checkmodulations conf incorrect')


class TestServiceOverrides(ConfFromText):

    def load_override(self, override):
        self.load("""
define host{
    use                 gen-host
    host_name           h1
    service_overrides   %s
}
define service{
    use                 gen-service
    host_name           h1
    service_description s1
    _LEVEL              low
}
""" % override)
        return self.conf.services.find_srv_by_name_and_hostname('h1', 's1')

    def test_good_values(self):
        for override, get in (('s1,_level high', lambda srv: srv.customs['_LEVEL']),
                              ('r:^s,_other high', lambda srv: srv.customs['_OTHER'])):
            service = self.load_override(override)
            self.assert_correct()
            self.assertEqual('high', get(service))
        service = self.load_override('s1,retry_check_interval 7')
        self.assert_correct()
        self.assertEqual(7, service.retry_interval)

    def test_unknown_property(self):
        self.load_override('s1,retry_intervall 3')
        self.assert_refused('[host::h1]', "'retry_intervall'", "'s1'")

    def test_bad_values(self):
        for prop, value in (('max_check_attempts', 'abc'), ('active_checks_enabled', 'maybe')):
            self.load_override('s1,%s %s' % (prop, value))
            self.assert_refused('[host::h1]', "'%s'" % prop, "'%s'" % value, "'s1'")

    def test_bad_expression(self):
        self.load_override('r:[a,max_check_attempts 3')
        self.assert_refused('[host::h1]', "'r:[a'")


if __name__ == '__main__':
    unittest.main()
