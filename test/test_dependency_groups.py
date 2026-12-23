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
                self.assert_links(self.conf.services,
                                  *[('h4/http', name + '/base') for name in names])
            with self.subTest(dependent_hostgroup_name=value):
                self.dependency('servicedependency', dependent_hostgroup_name=value,
                                host_name='h4', service_description='base',
                                dependent_service_description='http')
                self.assert_links(self.conf.services,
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


class TestDependentHosts(DependencyTest):
    """The hosts of the masters are dependent only when no dependent host is given."""

    def service_dependency(self, father='base', son='http', **hosts):
        self.dependency('servicedependency', service_description=father,
                        dependent_service_description=son, **hosts)

    def test_group_of_masters_and_dependent_host(self):
        self.service_dependency(hostgroup_name='linux', dependent_host_name='h4')
        self.assert_links(self.conf.services, ('h4/http', 'h1/base'), ('h4/http', 'h2/base'))

    def test_master_and_dependent_group(self):
        self.service_dependency(host_name='h4', dependent_hostgroup_name='linux')
        self.assert_links(self.conf.services, ('h1/http', 'h4/base'), ('h2/http', 'h4/base'))

    def test_same_service_on_both_sides(self):
        # http depended on itself, a loop
        self.service_dependency(father='http', hostgroup_name='linux', dependent_host_name='h4')
        self.assert_links(self.conf.services, ('h4/http', 'h1/http'), ('h4/http', 'h2/http'))
        self.service_dependency(father='http', host_name='h4', dependent_hostgroup_name='linux')
        self.assert_links(self.conf.services, ('h1/http', 'h4/http'), ('h2/http', 'h4/http'))

    def test_two_groups(self):
        self.service_dependency(hostgroup_name='linux', dependent_hostgroup_name='windows')
        self.assert_links(self.conf.services, ('h3/http', 'h1/base'), ('h3/http', 'h2/base'))

    def test_dependent_host_and_group(self):
        self.service_dependency(host_name='h1', dependent_host_name='h4',
                                dependent_hostgroup_name='windows')
        self.assert_links(self.conf.services, ('h3/http', 'h1/base'), ('h4/http', 'h1/base'))

    def test_no_dependent_host(self):
        self.service_dependency(host_name='h1')
        self.assert_links(self.conf.services, ('h1/http', 'h1/base'))
        # Every host of the masters depends on every one
        self.service_dependency(hostgroup_name='linux')
        self.assert_links(self.conf.services, *[(son + '/http', father + '/base')
                                                for son in ('h1', 'h2') for father in ('h1', 'h2')])
        self.service_dependency(hostgroup_name='windows', host_name='h1')
        self.assert_links(self.conf.services, *[(son + '/http', father + '/base')
                                                for son in ('h1', 'h3') for father in ('h1', 'h3')])

    def test_empty_directive_is_like_no_directive(self):
        self.service_dependency(hostgroup_name='windows', dependent_host_name='')
        self.assert_links(self.conf.services, ('h3/http', 'h3/base'))

    def test_empty_dependent_group(self):
        objects = OBJECTS + "define hostgroup{\n hostgroup_name empty\n}\n"
        self.service_dependency(host_name='h1', dependent_hostgroup_name='empty', objects=objects)
        self.assert_links(self.conf.services)
        self.assertIn('is ignored, it matches no host', self.logs())


if __name__ == '__main__':
    unittest.main()
