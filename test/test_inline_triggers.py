#!/usr/bin/env python

# The code of the "trigger" property reaches all the services of a definition.

from conf_from_text import ConfFromText, unittest

HOSTS = """
define host{
    name                web
    register            0
    use                 gen-host
}
define host{
    use                 web
    host_name           h1
    _disks              a,b
}
define host{
    use                 web
    host_name           h2
    _disks              c
}
"""


class TestInlineTriggers(ConfFromText):

    def check_triggers(self, names, props):
        self.load(HOSTS + "define service{\n use gen-service\n trigger self.output = 'x'\n"
                          " %s\n}\n" % props)
        self.assert_correct()
        self.assertEqual(names, sorted(s.get_full_name() for s in self.conf.services))
        for service in self.conf.services:
            self.assertEqual(["self.output = 'x'"], [t.code_src for t in service.triggers])

    def test_one_host(self):
        self.check_triggers(['h1/s'], 'host_name h1\n service_description s')

    def test_several_hosts(self):
        self.check_triggers(['h1/s', 'h2/s'], 'host_name h1,h2\n service_description s')

    def test_host_template(self):
        self.check_triggers(['h1/s', 'h2/s'],
                            'host_name web\n register 0\n service_description s')

    def test_duplicate_foreach(self):
        self.check_triggers(['h1/s a', 'h1/s b', 'h2/s c'],
                            'host_name h1,h2\n service_description s $KEY$\n'
                            ' duplicate_foreach _disks')


if __name__ == '__main__':
    unittest.main()
