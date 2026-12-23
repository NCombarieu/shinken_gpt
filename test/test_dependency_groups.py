#!/usr/bin/env python

# The hosts and the groups of hosts of the dependencies: which services and
# hosts are really linked.

from conf_from_text import ConfFromText, unittest


def hosts(*names):
    return ''.join("define host{\n use gen-host\n host_name %s\n}\n" % name for name in names)


def services(host_names, *descriptions):
    return ''.join("define service{\n use gen-service\n host_name %s\n service_description %s\n}\n"
                   % (host_names, description) for description in descriptions)


# h1 and h2 are in linux, h3 and h4 in no group
OBJECTS = hosts('h1', 'h2', 'h3', 'h4') + services('h1,h2,h3,h4', 'base', 'http') + """
define hostgroup{
    hostgroup_name      linux
    members             h1,h2
}
define hostgroup{
    hostgroup_name      windows
    members             h3
}
"""


class DependencyTest(ConfFromText):

    def dependency(self, my_type, objects=OBJECTS, **directives):
        """Load a configuration with this dependency."""
        self.load("%sdefine %s{\n%s}\n" % (objects, my_type, ''.join(
            ' %s %s\n' % item for item in directives.items())))

    def links(self, items):
        """The dependencies written in the configuration, (son, father) for each."""
        res = set()
        for item in items:
            for dep in item.act_depend_of:
                # a service always depends on its host
                if dep[0] is not getattr(item, 'host', None):
                    res.add((item.get_full_name(), dep[0].get_full_name()))
        return sorted(res)

    def assert_links(self, items, *expected):
        self.assert_correct()
        self.assertEqual(sorted(expected), self.links(items))


class TestEmptyNames(DependencyTest):

    LISTS = ('linux,', 'linux, ', ',linux', 'linux,,windows')

    def test_groups_of_a_hostdependency(self):
        for value in self.LISTS:
            fathers = ['h1', 'h2'] + ['h3'] * ('windows' in value)
            with self.subTest(hostgroup_name=value):
                self.dependency('hostdependency', hostgroup_name=value, dependent_host_name='h4')
                self.assert_links(self.conf.hosts, *[('h4', father) for father in fathers])
            with self.subTest(dependent_hostgroup_name=value):
                self.dependency('hostdependency', dependent_hostgroup_name=value, host_name='h4')
                self.assert_links(self.conf.hosts, *[(son, 'h4') for son in fathers])

    def test_groups_of_a_servicedependency(self):
        for value in self.LISTS:
            names = ['h1', 'h2'] + ['h3'] * ('windows' in value)
            with self.subTest(hostgroup_name=value):
                self.dependency('servicedependency', hostgroup_name=value,
                                dependent_host_name='h4', service_description='base',
                                dependent_service_description='http')
                self.assertIn(('h4/http', 'h1/base'), self.links(self.conf.services))
                self.assert_correct()
            with self.subTest(dependent_hostgroup_name=value):
                self.dependency('servicedependency', dependent_hostgroup_name=value,
                                host_name='h4', dependent_host_name='h4',
                                service_description='base',
                                dependent_service_description='http')
                self.assert_links(self.conf.services, ('h4/http', 'h4/base'),
                                  *[(name + '/http', 'h4/base') for name in names])
            with self.subTest(explode_hostgroup=value):
                self.dependency('servicedependency', hostgroup_name=value, explode_hostgroup=1,
                                service_description='base', dependent_service_description='http')
                self.assert_links(self.conf.services,
                                  *[(name + '/http', name + '/base') for name in names])

    def test_hosts_and_services(self):
        for value in ('h1,', ',h1', 'h1,,h2'):
            names = ['h1'] + ['h2'] * ('h2' in value)
            with self.subTest(host_name=value):
                self.dependency('hostdependency', host_name=value, dependent_host_name='h4')
                self.assert_links(self.conf.hosts, *[('h4', name) for name in names])
            with self.subTest(dependent_host_name=value):
                self.dependency('hostdependency', dependent_host_name=value, host_name='h4')
                self.assert_links(self.conf.hosts, *[(name, 'h4') for name in names])
            with self.subTest(service_host_name=value):
                self.dependency('servicedependency', host_name=value, dependent_host_name='h4',
                                service_description='base', dependent_service_description='http')
                self.assert_links(self.conf.services,
                                  *[('h4/http', name + '/base') for name in names])
        for value in ('http,', ',http', 'http,,http'):
            with self.subTest(dependent_service_description=value):
                self.dependency('servicedependency', host_name='h1',
                                service_description='base', dependent_service_description=value)
                self.assert_links(self.conf.services, ('h1/http', 'h1/base'))

    def test_only_empty_names(self):
        self.dependency('hostdependency', hostgroup_name=',', dependent_host_name='h4')
        self.assert_links(self.conf.hosts)
        self.assertIn('is ignored, it matches no host', self.logs())
        self.dependency('hostdependency', host_name=',', dependent_host_name='h4')
        self.assert_refused('hostdependency', 'has no host_name')
        self.dependency('servicedependency', host_name='h1', service_description=',',
                        dependent_service_description='http')
        self.assert_refused('servicedependency', 'has no service_description')


if __name__ == '__main__':
    unittest.main()
