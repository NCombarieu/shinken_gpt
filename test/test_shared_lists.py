#!/usr/bin/env python

# The value a host, service or contact inherits from a template belongs to it:
# what is added to one object must not reach the template nor its siblings.

from conf_from_text import ConfFromText, contacts, unittest

GROUPS = contacts('root', 'a1', 'a2', 'b1', 'b2') + """
define contactgroup{
    contactgroup_name   ga
    members             a1,a2
}
define contactgroup{
    contactgroup_name   gb
    members             b1,b2
}
"""


class TestSharedLists(ConfFromText):

    def host_contacts(self, name):
        return self.names(self.conf.hosts.find_by_name(name).contacts)

    def service_contacts(self, host, desc):
        service = self.conf.services.find_srv_by_name_and_hostname(host, desc)
        return self.names(service.contacts)

    def test_host_contact_groups_do_not_leak(self):
        self.load(GROUPS + """
define host{
    name            tpl
    use             gen-host
    register        0
    contacts        root
}
define host{
    use             tpl
    host_name       h1
    contact_groups  ga
}
define host{
    use             tpl
    host_name       h2
    contact_groups  gb
}
define host{
    use             tpl
    host_name       h3
}
""")
        self.assert_correct()
        self.assertEqual(['a1', 'a2', 'root'], self.host_contacts('h1'))
        self.assertEqual(['b1', 'b2', 'root'], self.host_contacts('h2'))
        self.assertEqual(['root'], self.host_contacts('h3'))

    def test_host_plus_contacts_do_not_leak(self):
        self.load(GROUPS + """
define host{
    name            tpl
    use             gen-host
    register        0
    contacts        +root
}
define host{
    use             tpl
    host_name       h1
    contacts        +a1
    contact_groups  gb
}
define host{
    use             tpl
    host_name       h2
    contacts        +a2
}
define host{
    use             tpl
    host_name       h3
    contact_groups  ga
}
""")
        self.assert_correct()
        self.assertEqual(['a1', 'b1', 'b2', 'root'], self.host_contacts('h1'))
        self.assertEqual(['a2', 'root'], self.host_contacts('h2'))
        self.assertEqual(['a1', 'a2', 'root'], self.host_contacts('h3'))

    def test_service_contact_groups_do_not_leak(self):
        self.load(GROUPS + """
define service{
    name                tpl
    use                 gen-service
    register            0
    contacts            root
}
define host{
    use                 gen-host
    host_name           h1
    contacts            root
}
define service{
    use                 tpl
    host_name           h1
    service_description s1
    contact_groups      ga
}
define service{
    use                 tpl
    host_name           h1
    service_description s2
    contact_groups      gb
}
define service{
    use                 tpl
    host_name           h1
    service_description s3
}
""")
        self.assert_correct()
        self.assertEqual(['a1', 'a2', 'root'], self.service_contacts('h1', 's1'))
        self.assertEqual(['b1', 'b2', 'root'], self.service_contacts('h1', 's2'))
        self.assertEqual(['root'], self.service_contacts('h1', 's3'))

    def test_inherited_list_does_not_grow_with_the_number_of_hosts(self):
        """The template contacts were added again for each host: a quadratic load."""
        self.load(GROUPS + """
define host{
    name            tpl
    use             gen-host
    register        0
    contacts        root
    contact_groups  ga
}
""" + ''.join("define host{\n use tpl\n host_name h%d\n}\n" % i for i in range(200)))
        self.assert_correct()
        for i in (0, 199):
            self.assertEqual(['a1', 'a2', 'root'], self.host_contacts('h%d' % i))

        # Same thing, but look at the lists before they are linked
        conf = self.conf.__class__()
        raw = conf.read_config_buf(conf.read_config(self.config_files))
        for kind in ('arbiter', 'module'):
            conf.create_objects_for_type(raw, kind)
        conf.create_objects(raw)
        conf.linkify_templates()
        conf.apply_inheritance()
        conf.explode()
        self.assertEqual(['root', 'a1', 'a2'],
                         conf.hosts.find_tpl_by_name('tpl').contacts)
        lists = [host.contacts for host in conf.hosts]
        self.assertEqual(len(lists), len({id(contacts) for contacts in lists}))
        self.assertLessEqual(max(len(contacts) for contacts in lists), 5)

    def test_duplicate_foreach_service_dependencies(self):
        """All the generated services depended on the service of the first key."""
        self.load("""
define host{
    use                     gen-host
    host_name               h1
    _DISKS                  C,D,E
}
define service{
    use                     gen-service
    host_name               h1
    service_description     Base $KEY$
    duplicate_foreach       _DISKS
}
define service{
    use                     gen-service
    host_name               h1
    service_description     Disk $KEY$
    duplicate_foreach       _DISKS
    service_dependencies    ,Base $KEY$
}
""")
        self.assert_correct()
        for key in 'CDE':
            disk = self.conf.services.find_srv_by_name_and_hostname('h1', 'Disk ' + key)
            fathers = [dep[0].get_name() for dep in disk.act_depend_of
                       if dep[0].my_type == 'service']
            self.assertEqual(['Base ' + key], fathers)


if __name__ == '__main__':
    unittest.main()
