#!/usr/bin/env python

# The groups and the contacts without alias or display_name have their name.

from conf_from_text import ConfFromText, contacts, unittest


class TestDefaultAliases(ConfFromText):

    def test_default_aliases(self):
        groups = """
define %(kind)s{
    %(kind)s_name       noalias
}
define %(kind)s{
    %(kind)s_name       other
    alias               its alias
}
"""
        self.load(contacts('admin') + ''.join(groups % {'kind': kind} for kind in (
            'contactgroup', 'hostgroup', 'servicegroup')) + """
define contact{
    contact_name        john
    display_name        John
    alias               John Smith
    notificationways    nw
}
define host{
    use                 gen-host
    host_name           h1
}
define service{
    use                 gen-service
    host_name           h1
    service_description s1
}
""")
        self.assert_correct()
        for groups in (self.conf.contactgroups, self.conf.hostgroups, self.conf.servicegroups):
            for name, alias in (('noalias', 'noalias'), ('other', 'its alias')):
                group = groups.find_by_name(name)
                self.assertEqual(alias, group.alias)
                # What Livestatus and the other interfaces receive
                brok = group.get_initial_status_brok()
                brok.prepare()
                self.assertEqual(alias, brok.data['alias'])
        self.assertEqual('admin', self.conf.contacts.find_by_name('admin').display_name)
        self.assertEqual('John', self.conf.contacts.find_by_name('john').display_name)
        # With the alias "none", all their commands had the author "none" in Thruk
        for name, alias in (('admin', 'admin'), ('john', 'John Smith')):
            brok = self.conf.contacts.find_by_name(name).get_initial_status_brok()
            brok.prepare()
            self.assertEqual(alias, brok.data['alias'])
        self.assertEqual('h1', self.conf.hosts.find_by_name('h1').display_name)
        service = self.conf.services.find_srv_by_name_and_hostname('h1', 's1')
        self.assertEqual('s1', service.display_name)


if __name__ == '__main__':
    unittest.main()
