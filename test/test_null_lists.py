#!/usr/bin/env python

# The value null cancels the inheritance of a list, like it does for a string.

from conf_from_text import ConfFromText, contacts, unittest

OBJECTS = contacts('c1', 'c2', 'c3') + """
define contactgroup{
    contactgroup_name   team
    members             c3
}
define hostgroup{
    hostgroup_name      linux
}
define host{
    name                top
    register            0
    use                 gen-host
    contacts            c1
    contact_groups      team
    hostgroups          linux
    notes               notes of top
}
define host{
    use                 top
    host_name           h1
}
define host{
    use                 top
    host_name           h2
    contacts            null
    contact_groups      null
    hostgroups          null
    notes               null
}
define host{
    name                nobody
    register            0
    use                 top
    contacts            null
    contact_groups      null
}
define host{
    use                 nobody
    host_name           h3
    contacts            +c2
}
"""


class TestNullLists(ConfFromText):

    def contacts_of_service(self, props):
        self.load(OBJECTS + "define service{\n use gen-service\n host_name h1\n"
                            " service_description s1\n %s\n}\n" % props)
        self.assert_correct()
        return self.names(self.conf.services.find_srv_by_name_and_hostname('h1', 's1').contacts)

    def test_hosts(self):
        self.load(OBJECTS)
        self.assert_correct()
        (h1, h2, h3) = [self.conf.hosts.find_by_name(name) for name in ('h1', 'h2', 'h3')]
        self.assertEqual(['c1', 'c3'], self.names(h1.contacts))
        self.assertEqual(['linux'], self.names(h1.hostgroups))
        self.assertEqual([[], [], ''], [h2.contacts, h2.hostgroups, h2.notes])
        self.assertEqual(['c2'], self.names(h3.contacts))

    def test_service_under_a_host_with_contacts(self):
        self.assertEqual(['c1', 'c3'], self.contacts_of_service(''))
        self.assertEqual([], self.contacts_of_service('contacts null'))
        self.assertEqual([], self.contacts_of_service('contacts null\n contact_groups null'))
        self.assertEqual(['c3'], self.contacts_of_service('contacts null\n contact_groups team'))

    def test_service_template_applied_to_host_templates(self):
        self.load(OBJECTS + """
define service{
    name                quiet
    register            0
    use                 gen-service
    contacts            null
    contact_groups      null
}
define service{
    use                 quiet
    register            0
    host_name           top
    service_description s1
}
""")
        self.assert_correct()
        service = self.conf.services.find_srv_by_name_and_hostname('h1', 's1')
        self.assertEqual([], service.contacts)

    def test_a_number_has_no_null(self):
        for prop in ('notification_interval', 'notifications_enabled'):
            self.load(OBJECTS + "define host{\n use top\n host_name h4\n %s null\n}\n" % prop)
            self.assert_refused("parameter '%s': null only cancels the inheritance of a name or "
                                "of a list, write the value" % prop)


if __name__ == '__main__':
    unittest.main()
