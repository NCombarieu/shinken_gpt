#!/usr/bin/env python

# use_ssl and ca_cert of the main configuration file, for the connections of
# the arbiter to the other daemons.

from conf_from_text import ConfFromText, unittest

KINDS = ('scheduler', 'poller', 'reactionner', 'broker', 'receiver', 'arbiter')


def daemons(*names_and_lines):
    """One daemon of each kind for each (name, additional line)."""
    return ''.join("""
define %(kind)s{
    %(kind)s_name   %(name)s
    address         192.0.2.1
    port            7000
    %(line)s
}
""" % {'kind': kind, 'name': name, 'line': line} for kind in KINDS
        for (name, line) in names_and_lines)


class TestUseSslInheritance(ConfFromText):

    def check(self, daemon, use_ssl):
        for kind in KINDS:
            links = getattr(self.conf, kind + 's')
            link = links.find_by_name(daemon)
            self.assertIs(use_ssl, link.use_ssl, kind)
            link.create_connection()
            self.assertEqual('%s://192.0.2.1:7000/' % ('https' if use_ssl else 'http'), link.uri)
            # For the other daemons that connect to it
            if kind in ('poller', 'reactionner'):
                self.assertIs(use_ssl, link.give_satellite_cfg()['use_ssl'])

    def test_inherited_unless_it_is_set(self):
        objects = daemons(('nothing', ''), ('yes', 'use_ssl 1'), ('no', 'use_ssl 0'))
        # In this order: nothing must be left in the classes by the previous configuration
        for (params, expected) in (('', False), ('use_ssl=1\n', True), ('use_ssl=0\n', False)):
            self.load(objects, params)
            self.assert_correct()
            self.check('nothing', expected)
            self.check('yes', True)
            self.check('no', False)

    def test_daemons_added_by_default(self):
        self.load('', 'use_ssl=1\n')
        self.assert_correct()
        for kind in ('scheduler', 'poller', 'reactionner', 'broker', 'arbiter'):
            (link,) = getattr(self.conf, kind + 's')
            self.assertIs(True, link.use_ssl, kind)

    def test_empty_ca_cert(self):
        """No authority, like in the ini file of the other daemons."""
        self.load('', 'ca_cert=\n')
        self.assert_correct()
        self.assertEqual('', self.conf.ca_cert)
        self.load('', 'ca_cert=/etc/shinken/certs/ca.pem\n')
        self.assertEqual('/etc/shinken/certs/ca.pem', self.conf.ca_cert)
        # The other ones still need a value
        self.load('', 'server_cert=\n')
        self.assert_refused('the parameter server_cert is malformed! (no value after =)')


if __name__ == '__main__':
    unittest.main()
