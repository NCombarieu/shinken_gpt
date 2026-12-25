#!/usr/bin/env python

# The + of the additive inheritance only means something in a list. Elsewhere it
# is a character of the value, like in a phone number.

from conf_from_text import ConfFromText, contacts, unittest
from shinken.macroresolver import MacroResolver
from shinken.objects.host import Host

HOST = "define host{\n use gen-host\n host_name h1\n}\n"


class TestPlusInSingleValues(ConfFromText):

    def test_phone_numbers(self):
        self.load("""
define contact{
    contact_name        admin
    notificationways    nw
    pager               +33612345678
    address1            +33187654321
    _PHONE              +33111111111
}
define contact{
    name                tpl
    register            0
    notificationways    nw
    pager               +33622222222
}
define contact{
    contact_name        other
    use                 tpl
}
""" + HOST)
        self.assert_correct()
        admin = self.conf.contacts.find_by_name('admin')
        self.assertEqual('+33612345678', admin.pager)
        self.assertEqual('+33187654321', admin.address1)
        self.assertEqual('+33111111111', admin.customs['_PHONE'])
        self.assertEqual('+33622222222', self.conf.contacts.find_by_name('other').pager)
        macros = MacroResolver().resolve_simple_macros_in_string(
            '$CONTACTPAGER$ $_CONTACTPHONE$', [admin])
        self.assertEqual('+33612345678 +33111111111', macros)

    def test_lists_are_still_additive(self):
        self.load(contacts('c1', 'c2') + """
define host{
    name            tpl
    use             gen-host
    register        0
    contacts        c1
}
define host{
    use             tpl
    host_name       h1
    contacts        +c2
}
""")
        self.assert_correct()
        self.assertEqual(['c1', 'c2'], self.names(self.conf.hosts.find_by_name('h1').contacts))

    def test_plus_in_an_unknown_directive(self):
        # It stopped the arbiter on Python 3: "dictionary changed size during iteration"
        self.load("""
define host{
    use             gen-host
    host_name       h1
    unknown_thing   +a
    unknown_thing   b
    _KNOWN          c
}
""")
        self.assert_correct()
        host = self.conf.hosts.find_by_name('h1')
        # Not a custom variable: its name would lose its first letter, and a list can not go
        # into the environment of a plugin
        self.assertEqual({'_KNOWN': 'c'}, host.customs)
        self.assertEqual('c', MacroResolver().get_env_macros([host])['NAGIOS__HOSTKNOWN'])
        item = Host({'host_name': ['h2'], 'unknown_thing': ['+a', 'b']})
        item.templates = []
        item.get_customs_properties_by_inheritance(0)
        self.assertEqual(['a', 'b'], item.unknown_thing)
        self.assertEqual(({}, {}), (item.customs, item.plus))

    def test_plus_in_the_old_name_of_a_list(self):
        self.load("""
define hostgroup{
    hostgroup_name  linux
}
define hostgroup{
    hostgroup_name  web
}
define host{
    name            tpl
    use             gen-host
    register        0
    hostgroups      linux
}
define host{
    use             tpl
    host_name       h1
    hostgroup       +web
}
""")
        self.assert_correct()
        host = self.conf.hosts.find_by_name('h1')
        self.assertEqual(['linux', 'web'], self.names(host.hostgroups))


if __name__ == '__main__':
    unittest.main()
