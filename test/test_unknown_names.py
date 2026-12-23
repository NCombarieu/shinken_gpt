#!/usr/bin/env python

# A typing error in the name of a type, a group or a realm was ignored without a
# word. The configuration is still accepted, but a warning tells it.

from conf_from_text import ConfFromText, contacts, unittest

# What each kind of group contains
MEMBERS = {
    'hostgroup': ('h1', 'h2', 'h3'),
    'contactgroup': ('c1', 'c2', 'c3'),
    'servicegroup': ('h1,s1', 'h2,s1', 'h3,s1'),
}
OBJECTS = contacts('c1', 'c2', 'c3') + ''.join("""
define host{
    use                 gen-host
    host_name           h%d
}
""" % i for i in (1, 2, 3)) + """
define service{
    use                 gen-service
    host_name           h1,h2,h3
    service_description s1
}
"""


class TestUnknownNames(ConfFromText):

    def assert_warned(self, *messages):
        self.assert_correct()
        warnings = [line for line in self.logs().splitlines() if 'WARNING' in line]
        self.assertTrue([line for line in warnings if all(msg in line for msg in messages)],
                        '%r not in %s' % (messages, '\n'.join(warnings)))

    def load_groups(self, kind, **sub_groups):
        """Load groups g1, g2... that have a member and some sub groups."""
        text = ''
        for i, (name, subs) in enumerate(sorted(sub_groups.items())):
            text += "define %s{\n %s_name %s\n members %s\n" % (kind, kind, name, MEMBERS[kind][i])
            if subs:
                text += " %s_members %s\n" % (kind, subs)
            text += "}\n"
        self.load(text + OBJECTS)
        self.assert_correct()
        groups = getattr(self.conf, kind + 's')
        return {name: ['%s,%s' % (member.host_name, member.service_description)
                       if kind == 'servicegroup' else member.get_name()
                       for member in groups.find_by_name(name).members] for name in sub_groups}

    def test_unknown_type(self):
        self.load("define hostt{\n host_name nope\n}\n" + OBJECTS)
        self.assert_warned("'hostt'", 'test.cfg:1')

    def test_sub_groups(self):
        """The groups get the members of their sub groups, at any depth."""
        for kind, (one, two, three) in MEMBERS.items():
            self.assertEqual({'g1': [one, two, three], 'g2': [two, three], 'g3': [three]},
                             self.load_groups(kind, g1='g2', g2='g3', g3=''))
            # Two ways to the same group are not a loop
            self.assertEqual({'g1': [one, two, three], 'g2': [two, three], 'g3': [three]},
                             self.load_groups(kind, g1='g2,g3', g2='g3', g3=''))
            self.assertNotIn('loop', self.logs())

    def test_unknown_sub_group(self):
        for kind, (one, two, _) in MEMBERS.items():
            self.assertEqual({'g1': [one, two], 'g2': [two]},
                             self.load_groups(kind, g1='nope,g2', g2=''))
            self.assert_warned('[%s::g1]' % kind, kind + '_members', "'nope'", 'test.cfg:1')

    def test_loop_in_sub_groups(self):
        for kind, (one, two, three) in MEMBERS.items():
            self.assertEqual({'g1': [one, two], 'g2': [two, one], 'g3': [three, one, two]},
                             self.load_groups(kind, g1='g2', g2='g1', g3='g1'))
            self.assert_warned('[%s::g1]' % kind, 'loop', 'test.cfg:1')
            self.assert_warned('[%s::g2]' % kind, 'loop')
            self.assertNotIn('[%s::g3]' % kind, self.logs())

    def test_unknown_sub_realm(self):
        self.load("define realm{\n realm_name All\n default 1\n realm_members Europ\n}\n" + OBJECTS)
        self.assert_warned('[realm::All]', 'realm_members', "'Europ'", 'test.cfg:1')

    def test_service_group_with_a_host_alone(self):
        self.load("""define servicegroup{
    servicegroup_name   g1
    members             h1,s1,h2
}
define service{
    use                 gen-service
    host_name           h3
    service_description s3
    servicegroups       g1
}
""" + OBJECTS)
        self.assert_warned('[servicegroup::g1]', "'h2'", 'test.cfg:1')
        self.assertEqual(['h1/s1', 'h3/s3'], [service.get_full_name() for service in
                                              self.conf.servicegroups.find_by_name('g1').members])

    def test_service_on_an_unknown_group(self):
        """The message has the unknown group alone, not all the groups of the service."""
        self.load("""define hostgroup{
    hostgroup_name      linux
    members             h1
}
define service{
    use                 gen-service
    hostgroup_name      linux,linxu
    service_description s3
}
""" + OBJECTS)
        self.assert_refused("the hostgroup 'linxu' is unknown")

    def test_service_dependencies_with_an_odd_number_of_values(self):
        self.load("""define service{
    use                     gen-service
    host_name               h3
    service_description     s3
    service_dependencies    h1,s1,h2
}
""" + OBJECTS)
        self.assert_warned('service_dependencies', "'h2'", 'test.cfg:1')
        self.assertEqual(['h1/s1'], [dep.service_description.get_full_name()
                                     for dep in self.conf.servicedependencies])


if __name__ == '__main__':
    unittest.main()
