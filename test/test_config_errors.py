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


if __name__ == '__main__':
    unittest.main()
