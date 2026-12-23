#!/usr/bin/env python

# An object without its name must be reported, never end with a traceback.

from conf_from_text import ConfFromText, contacts, unittest

from shinken.objects.config import Config

HOST = "define host{\n use gen-host\n host_name h1\n}\n"


class TestNamelessObjects(ConfFromText):

    def test_service_without_description(self):
        for host in ('', ' service_includes other\n', ' service_excludes other\n'):
            self.load("define service{\n use gen-service\n host_name h1\n}\n"
                      "define host{\n use gen-host\n host_name h1\n%s}\n" % host)
            self.assert_refused('service_description', 'test.cfg:1')

    def test_all_types(self):
        """Every type of object that has a name, defined without it."""
        for kind, (_, clss, _, _) in sorted(Config.types_creations.items()):
            name = getattr(clss, 'name_property', '')
            if not name or kind in ('service', 'serviceextinfo'):
                continue
            with self.subTest(kind):
                self.load("define %s{\n notes nameless\n}\n" % kind + HOST)
                message = 'a %s has been defined without %s in ' % (kind, name)
                if kind in ('hostextinfo', 'module', 'timeperiod'):
                    self.assert_correct()
                    self.assertIn('WARNING: [Shinken] [config] ' + message, self.logs())
                else:
                    self.assert_refused(message, 'test.cfg:1')

    def test_contact_with_an_alias(self):
        """The alias of a contact is used as its name."""
        self.load("define contact{\n alias admin\n notificationways nw\n}\n"
                  "define host{\n use gen-host\n host_name h1\n contacts admin\n}\n")
        self.assert_correct()
        self.assertEqual(['admin'], self.names(self.conf.hosts.find_by_name('h1').contacts))


if __name__ == '__main__':
    unittest.main()
