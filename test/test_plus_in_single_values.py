#!/usr/bin/env python

# The + of the additive inheritance only means something in a list. Elsewhere it
# is a character of the value, like in a phone number.

from conf_from_text import ConfFromText, contacts, unittest
from shinken.macroresolver import MacroResolver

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


if __name__ == '__main__':
    unittest.main()
