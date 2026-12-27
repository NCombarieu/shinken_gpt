#!/usr/bin/env python

# A host has up to 32 other addresses, for the macros $HOSTADDRESS0$ to 31.

import pickle

from conf_from_text import ConfFromText, unittest
from shinken.macroresolver import MacroResolver


class TestHostAddresses(ConfFromText):

    def test_addresses_in_the_scheduler(self):
        self.load("""
define host{
    name            tpl
    register        0
    use             gen-host
    address31       192.0.2.31
}
define host{
    use             tpl
    host_name       h1
    address6        2001:db8::1
}
""")
        self.assert_correct()
        self.assertNotIn('Guessing the property address', self.logs())
        # The scheduler receives a pickled host
        host = pickle.loads(pickle.dumps(self.conf.hosts.find_by_name('h1')))
        line = MacroResolver().resolve_simple_macros_in_string(
            '$HOSTADDRESS6$,$HOSTADDRESS31$,$HOSTADDRESS1$', host.get_data_for_checks())
        self.assertEqual('2001:db8::1,192.0.2.31,', line)


if __name__ == '__main__':
    unittest.main()
