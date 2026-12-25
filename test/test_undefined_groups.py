#!/usr/bin/env python

# A host, a service or a contact names a group that is not defined.

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = """
define host{
    use                     gen-host
    host_name               h1
    hostgroups              %(hostgroups)s
    contacts                c1
}
define host{
    use                     gen-host
    host_name               h2
    hostgroups              %(hostgroups)s
    contacts                c1
}
define service{
    use                     gen-service
    host_name               h1
    service_description     s1
    servicegroups           %(servicegroups)s
    contacts                c1
}
define hostgroup{
    hostgroup_name          linux
}
define servicegroup{
    servicegroup_name       web
}
define contactgroup{
    contactgroup_name       admins
}
""" + contacts('c1') + """
define contact{
    contact_name            c2
    notificationways        nw
    contactgroups           %(contactgroups)s
}
"""


class TestUndefinedGroups(ConfFromText):

    def warnings(self, **groups):
        self.load(OBJECTS % groups)
        self.assert_correct()
        return [line.split('WARNING: [Shinken] ')[1] for line in self.logs().splitlines()
                if 'WARNING' in line and 'group' in line]

    def test_defined_groups(self):
        for more in ('', ',', ' , '):
            with self.subTest(more=more):
                self.assertEqual([], self.warnings(
                    hostgroups='linux' + more, servicegroups='web' + more,
                    contactgroups='admins' + more))
                for name in ('hostgroups', 'servicegroups', 'contactgroups'):
                    self.assertEqual(1, len(getattr(self.conf, name)), name)

    def test_undefined_groups(self):
        host, contact, service = sorted(self.warnings(
            hostgroups='linus', servicegroups='wed', contactgroups='admin'),
            key=lambda line: line.split(':')[0].replace('contact', 'm'))
        # The groups are created, as before
        self.assertEqual(['linus', 'linux'], self.names(self.conf.hostgroups))
        self.assertIn('[hostgroup::linus] this group is not defined', host)
        self.assertIn("like 'h1' in ", host)
        self.assertIn('test.cfg:2', host)
        self.assertIn('[contactgroup::admin] this group is not defined', contact)
        self.assertIn("like 'c2' in ", contact)
        self.assertIn('[servicegroup::wed] this group is not defined', service)
        self.assertIn("like 'h1/s1' in ", service)


if __name__ == '__main__':
    unittest.main()
