#!/usr/bin/env python

# The serviceextinfo objects complete the services.

from conf_from_text import ConfFromText, unittest

SERVICES = """
define host{
    use                 gen-host
    host_name           h1
}
define host{
    use                 gen-host
    host_name           h2
}
define service{
    use                 gen-service
    host_name           h1,h2
    service_description s1
}
define service{
    use                 gen-service
    host_name           h1,h2
    service_description s2
}
"""


class TestServiceExtInfo(ConfFromText):

    def test_several_services_of_one_host(self):
        self.load(SERVICES + """
define serviceextinfo{
    host_name           h1, h2
    service_description s1
    notes               notes of s1
}
define serviceextinfo{
    host_name           h1, h2
    service_description s2
    notes               notes of s2
}
""")
        self.assert_correct()
        for host in ('h1', 'h2'):
            for name in ('s1', 's2'):
                service = self.conf.services.find_srv_by_name_and_hostname(host, name)
                self.assertEqual('notes of ' + name, service.notes)

    def test_missing_service_description(self):
        self.load("define serviceextinfo{\n host_name h1\n}\n" + SERVICES)
        self.assert_refused('serviceextinfo', 'service_description', 'test.cfg:1')

    def test_missing_host_name(self):
        # It was always accepted, and it completes nothing: hostgroup_name is
        # not a directive of this object
        self.load("""define serviceextinfo{
    hostgroup_name      linux
    service_description s1
    notes               notes of s1
}
define hostgroup{
    hostgroup_name      linux
    members             h1
}
""" + SERVICES)
        self.assert_correct()
        self.assertIn('a serviceextinfo has been defined without host_name', self.logs())
        self.assertIn('test.cfg:1, it is ignored', self.logs())

    def test_hostextinfo(self):
        self.load("""define host{
    use                 gen-host
    host_name           h1
    notes               notes of the host
}
define hostextinfo{
    host_name           h1
    notes               other notes
    icon_image          linux.png
    3d_coords           1,2,3
}
""")
        self.assert_correct()
        host = self.conf.hosts.find_by_name('h1')
        self.assertEqual(('notes of the host', 'linux.png', '1,2,3'),
                         (host.notes, host.icon_image, getattr(host, '3d_coords')))


if __name__ == '__main__':
    unittest.main()
