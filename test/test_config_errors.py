#!/usr/bin/env python

# A wrong value must give a configuration error that names the object, not a
# traceback nor silence.

import warnings

from conf_from_text import ConfFromText, contacts, unittest

HOST = """
define host{
    use             gen-host
    host_name       h1
}
"""


class TestContactErrors(ConfFromText):

    def test_correct_contact(self):
        self.load(HOST + contacts('admin'))
        self.assert_correct()

    def test_unknown_notificationway(self):
        self.load("define contact{\n contact_name admin\n notificationways nope\n}\n")
        self.assert_refused('[contact::admin]', "'nope'")

    def test_unknown_period(self):
        self.load("define contact{\n contact_name admin\n host_notification_period nope\n"
                  " service_notification_period 24x7\n host_notification_commands check\n"
                  " service_notification_commands check\n}\n")
        self.assert_refused('admin', 'host_notification_period', "'nope'")

    def test_bad_boolean(self):
        self.load("define contact{\n contact_name admin\n notificationways nw\n"
                  " host_notifications_enabled maybe\n}\n")
        self.assert_refused('[contact::admin]', 'host_notifications_enabled', "'maybe'")

    def test_checkmodulation_without_command(self):
        self.load("define checkmodulation{\n checkmodulation_name cm\n check_command\n}\n")
        self.assert_refused('checkmodulations conf incorrect')


class TestServiceOverrides(ConfFromText):

    def load_override(self, override):
        self.load("""
define host{
    use                 gen-host
    host_name           h1
    service_overrides   %s
}
define service{
    use                 gen-service
    host_name           h1
    service_description s1
    _LEVEL              low
}
""" % override)
        return self.conf.services.find_srv_by_name_and_hostname('h1', 's1')

    def test_good_values(self):
        for override, get in (('s1,_level high', lambda srv: srv.customs['_LEVEL']),
                              ('r:^s,_other high', lambda srv: srv.customs['_OTHER'])):
            service = self.load_override(override)
            self.assert_correct()
            self.assertEqual('high', get(service))
        service = self.load_override('s1,retry_check_interval 7')
        self.assert_correct()
        self.assertEqual(7, service.retry_interval)

    def test_unknown_property(self):
        self.load_override('s1,retry_intervall 3')
        self.assert_refused('[host::h1]', "'retry_intervall'", "'s1'")

    def test_bad_values(self):
        for prop, value in (('max_check_attempts', 'abc'), ('active_checks_enabled', 'maybe')):
            self.load_override('s1,%s %s' % (prop, value))
            self.assert_refused('[host::h1]', "'%s'" % prop, "'%s'" % value, "'s1'")

    def test_bad_expression(self):
        self.load_override('r:[a,max_check_attempts 3')
        self.assert_refused('[host::h1]', "'r:[a'")


class TestTemplatesErrors(ConfFromText):

    def test_host_template(self):
        self.load("""
define host{
    name                top
    register            0
    use                 gen-host
    max_check_attempts  abc
}
define host{
    name                middle
    register            0
    use                 top
}
define host{
    use                 middle
    host_name           h1
}
""")
        self.assert_refused("host template 'top'", 'test.cfg:2', 'max_check_attempts', "'abc'")
        self.assertEqual(1, self.logs().count("In the host template 'top'"))

    def test_service_template_of_a_host_template(self):
        services = """
define service{
    use                 gen-service
    host_name           %s
    service_description s1
    register            0
    check_interval      abc
}
define host{
    name                linux
    register            0
}
define host{
    use                 linux,gen-host
    host_name           h1
}
define host{
    use                 linux,gen-host
    host_name           h2
}
"""
        for expression in ('linux', 'linux & !other'):
            self.load(services % expression)
            self.assert_refused('service template', 'test.cfg:2', 'check_interval', "'abc'")

    def test_unused_template(self):
        """Only a warning: nothing uses the wrong value."""
        self.load(HOST + """
define host{
    name                unused
    register            0
    max_check_attempts  abc
}
define host{
    host_name           disabled
    register            0
}
""")
        self.assert_correct()
        self.assertIn("In the host template 'unused'", self.logs())

    def test_escalations(self):
        escalation = """
define hostescalation{
    %s
    host_name               h1
    first_notification      1
    last_notification       0
    contacts                admin
    notification_interval   %s
}
"""
        template = "define hostescalation{\n name tpl\n register 0\n first_notification abc\n}\n"
        self.load(HOST + contacts('admin') + escalation % ('', 30))
        self.assert_correct()
        self.load(HOST + contacts('admin') + escalation % ('', 'abc'))
        self.assert_refused('hostescalation', 'notification_interval', 'test.cfg:')
        self.load(HOST + contacts('admin') + template + escalation % ('use tpl', 30))
        self.assert_refused("hostescalation template 'tpl'", 'first_notification')

    def test_realm(self):
        self.load(HOST + "define realm{\n realm_name All\n default maybe\n}\n")
        self.assert_refused('[realm::All]', "'default'", "'maybe'")


class TestDependenciesErrors(ConfFromText):

    HOSTS = """
define host{
    use                 gen-host
    host_name           h1
    hostgroups          full
}
define host{
    use                 gen-host
    host_name           h2
    hostgroups          full
}
define hostgroup{
    hostgroup_name      full
}
define hostgroup{
    hostgroup_name      empty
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

    def load_dependency(self, kind, **props):
        """Load a dependency, defined on the first line of test.cfg."""
        self.load("define %sdependency{\n%s}\n" % (
            kind, ''.join(" %s %s\n" % item for item in props.items())) + self.HOSTS)

    def load_host(self, **props):
        self.load_dependency('host', **dict({'host_name': 'h1', 'dependent_host_name': 'h2'},
                                            **props))

    def load_service(self, without=(), **props):
        props = dict({'host_name': 'h1', 'service_description': 's1',
                      'dependent_host_name': 'h2', 'dependent_service_description': 's2'},
                     **props)
        self.load_dependency('service', **{prop: value for (prop, value) in props.items()
                                           if prop not in without})

    def test_correct_dependencies(self):
        self.load_host(dependency_period='24x7')
        self.assert_correct()
        self.assertIn('h1', self.names(
            dep[0] for dep in self.conf.hosts.find_by_name('h2').act_depend_of))
        self.load_service(dependency_period='24x7')
        self.assert_correct()
        s2 = self.conf.services.find_srv_by_name_and_hostname('h2', 's2')
        self.assertIn('h1/s1', [dep[0].get_full_name() for dep in s2.act_depend_of])

    def test_unknown_hostgroup(self):
        for load, kind in ((self.load_host, 'hostdependency'),
                           (self.load_service, 'servicedependency')):
            for prop in ('hostgroup_name', 'dependent_hostgroup_name'):
                load(**{prop: 'nope'})
                self.assert_refused(kind, 'test.cfg:1', prop, "'nope'")
        self.load_service(hostgroup_name='nope', explode_hostgroup=1)
        self.assert_refused('servicedependency', 'test.cfg:1', 'hostgroup_name', "'nope'")

    def test_empty_hostgroup(self):
        """Not an error: the hosts of a group can come later."""
        self.load_dependency('host', host_name='h1', dependent_hostgroup_name='empty')
        self.assert_correct()
        self.assertIn('matches no host', self.logs())
        self.load_service(without=['dependent_host_name', 'host_name'], hostgroup_name='empty')
        self.assert_correct()
        self.assertIn('matches no host', self.logs())

    def test_missing_fields(self):
        self.load_dependency('host', host_name='h1')
        self.assert_refused('hostdependency', 'test.cfg:1', 'no dependent_host_name')
        self.load_dependency('host', dependent_host_name='h1')
        self.assert_refused('hostdependency', 'test.cfg:1', 'no host_name')
        for prop in ('service_description', 'dependent_service_description', 'host_name'):
            self.load_service(without=[prop])
            self.assert_refused('servicedependency', 'test.cfg:1', 'no ' + prop)

    def test_missing_dependent_host(self):
        """The service depends on another one of the same host."""
        self.load_service(without=['dependent_host_name'], host_name='h1,h2')
        self.assert_correct()

    def test_wrong_values(self):
        for load, kind in ((self.load_host, 'hostdependency'),
                           (self.load_service, 'servicedependency')):
            load(dependency_period='nope')
            self.assert_refused(kind, 'test.cfg:1', 'dependency_period', "'nope'")
            load(inherits_parent='maybe')
            self.assert_refused(kind, 'test.cfg:1', 'inherits_parent', "'maybe'")

    def test_unknown_host(self):
        self.load_host(host_name='nope')
        self.assert_refused('host dependency', 'test.cfg:1', 'host_name', "'nope'")


class TestModuleErrors(ConfFromText):

    def test_unknown_module_of_a_module(self):
        """The configuration is still accepted, but the check of the configuration tells where"""
        self.load('define module{\n module_name m1\n module_type x\n modules m2, nope\n}\n'
                  'define module{\n module_name m2\n module_type x\n}\n')
        self.assert_correct()
        lines = [line for line in self.logs().splitlines() if 'WARNING' in line and 'nope' in line]
        self.assertEqual(1, len(lines), self.logs())
        self.assertIn("'m1'", lines[0])
        self.assertIn('test.cfg:1', lines[0])
        self.assertEqual(['m2'], self.names(self.conf.modules.find_by_name('m1').modules))


class TestDeprecatedPython(ConfFromText):

    def test_no_deprecated_call(self):
        """What a next version of Python will refuse"""
        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            self.load('define host{\n use gen-host\n host_name h1\n address   192.0.2.1 x\n}\n')
        self.assert_correct()
        self.assertEqual('192.0.2.1 x', self.conf.hosts.find_by_name('h1').address)


if __name__ == '__main__':
    unittest.main()
