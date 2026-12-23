#!/usr/bin/env python

# "+" adds a value to the ones of the templates. It must work the same way in a
# service of a host and in a service of a host template, like the ones of the packs.

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = contacts('bob', 'eve') + """
define contactgroup{
    contactgroup_name   admins
    members             bob
}
define contactgroup{
    contactgroup_name   users
    members             eve
}
define macromodulation{
    macromodulation_name    mm1
    _X                      1
}
define macromodulation{
    macromodulation_name    mm2
    _X                      2
}
define escalation{
    escalation_name         esc
    first_notification      1
    last_notification       0
    contacts                bob
}
define host{
    name                linux
    register            0
}
define host{
    use                 linux,gen-host
    host_name           h1
}
define service{
    name                parent
    register            0
    contacts            eve
    contact_groups      users
    servicegroups       sg0
    macromodulations    mm1
}
define servicegroup{
    servicegroup_name   sg0
}
define servicegroup{
    servicegroup_name   sg1
}
"""

# The two ways to attach a service to h1: the host, or its template
PLACES = ('host_name h1', 'host_name linux\n register 0')


class TestPlus(ConfFromText):

    def load_service(self, place, use, *lines):
        self.load(OBJECTS + "define service{\n use %s\n service_description s\n %s\n}\n"
                  % (use, '\n '.join((place,) + lines)))
        self.assert_correct()
        return self.conf.services.find_srv_by_name_and_hostname('h1', 's')

    def assert_names(self, prop, expected, use, *lines):
        for place in PLACES:
            with self.subTest(place=place, lines=lines, use=use):
                service = self.load_service(place, use, *lines)
                self.assertEqual(expected, self.names(getattr(service, prop)))

    def test_nothing_to_add_to(self):
        self.assert_names('contacts', ['bob'], 'gen-service', 'contacts +bob')
        self.assert_names('contacts', ['eve'], 'gen-service', 'contact_groups +users')
        self.assert_names('macromodulations', ['mm2'], 'gen-service', 'macromodulations +mm2')
        self.assert_names('escalations', ['esc'], 'gen-service', 'escalations +esc')

    def test_added_to_the_template(self):
        use = 'parent,gen-service'
        self.assert_names('contacts', ['bob', 'eve'], use, 'contacts +bob')
        self.assert_names('contacts', ['bob', 'eve'], use, 'contact_groups +admins')
        self.assert_names('macromodulations', ['mm1', 'mm2'], use, 'macromodulations +mm2')

    def test_servicegroups(self):
        for place in PLACES:
            with self.subTest(place=place):
                service = self.load_service(place, 'parent,gen-service', 'servicegroups +sg1')
                self.assertEqual({'sg0', 'sg1'}, {sg.get_name() for sg in service.servicegroups})
                self.assertEqual(['sg0', 'sg1'], self.names(self.conf.servicegroups))

    def test_duplicate_foreach(self):
        self.load(OBJECTS + """
define host{
    use                 linux,gen-host
    host_name           h2
    _DISKS              a,b
}
define service{
    use                 parent,gen-service
    register            0
    host_name           linux
    service_description disk $KEY$
    duplicate_foreach   _DISKS
    contacts            +bob
}
""")
        self.assert_correct()
        for name in ('disk a', 'disk b'):
            service = self.conf.services.find_srv_by_name_and_hostname('h2', name)
            self.assertEqual(['bob', 'eve'], self.names(service.contacts))


if __name__ == '__main__':
    unittest.main()
