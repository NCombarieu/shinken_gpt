#!/usr/bin/env python

# The keys of a duplicate_foreach property can have ranges of numbers.

import time

from conf_from_text import ConfFromText, unittest
from shinken.util import (get_key_value_sequence, GET_KEY_VALUE_SEQUENCE_ERROR_NODE,
                          GET_KEY_VALUE_SEQUENCE_ERROR_NOERROR,
                          GET_KEY_VALUE_SEQUENCE_ERROR_SYNTAX)


class TestKeyRanges(ConfFromText):

    def test_valid_keys(self):
        for entry, expected in {
                'C,D': ['C', 'D'],
                'eth[1-3]': ['eth1', 'eth2', 'eth3'],
                'eth[8-11]': ['eth8', 'eth9', 'eth10', 'eth11'],
                'eth[01-03]': ['eth01', 'eth02', 'eth03'],
                'eth[08-11]': ['eth08', 'eth09', 'eth10', 'eth11'],
                'eth[1-3,5]': ['eth1', 'eth2', 'eth3', 'eth5'],
                'eth[1, 3-4],lo': ['eth1', 'eth3', 'eth4', 'lo'],
                'eth[1-2]/[1-2]': ['eth1/1', 'eth1/2', 'eth2/1', 'eth2/2'],
                'Unit [1-2] Port [07-08]': ['Unit 1 Port 07', 'Unit 1 Port 08',
                                            'Unit 2 Port 07', 'Unit 2 Port 08'],
                '[0-10/5]': ['0', '5', '10'],
                '[2-2]': ['2'],
                # Only the lists of numbers are ranges
                'eth[1]': ['eth[1]'],
                'Disk [C]': ['Disk [C]'],
                'r[a-b]': ['r[a-b]'],
                'a-b': ['a-b']}.items():
            for values in ('', '$(80%)$$(90%)$'):
                keys, error = get_key_value_sequence(entry + values, '1')
                self.assertEqual(GET_KEY_VALUE_SEQUENCE_ERROR_NOERROR, error, entry)
                self.assertEqual(expected, [key['KEY'] for key in keys])
                if values:
                    self.assertEqual({'KEY': expected[-1], 'VALUE': '80%', 'VALUE1': '80%',
                                      'VALUE2': '90%'}, keys[-1])

    def test_values_are_not_ranges(self):
        keys, _ = get_key_value_sequence('C$([1-3,5])$,D$(2)$')
        self.assertEqual([('C', '[1-3,5]'), ('D', '2')], [(k['KEY'], k['VALUE']) for k in keys])

    def test_empty_elements_are_ignored(self):
        for entry in ('C,,D$(2)$', ',C,D$(2)$', 'C,D$(2)$,', 'C, ,D$(2)$', 'C,D$(2)$,,'):
            keys, error = get_key_value_sequence(entry, '1')
            self.assertEqual(GET_KEY_VALUE_SEQUENCE_ERROR_NOERROR, error, entry)
            self.assertEqual([('C', '1'), ('D', '2')], [(k['KEY'], k['VALUE']) for k in keys])
        for entry in ('', ',', ' , '):
            self.assertEqual((None, GET_KEY_VALUE_SEQUENCE_ERROR_SYNTAX),
                             get_key_value_sequence(entry, '1'), entry)

    def test_mistake_in_a_long_list(self):
        """The time doubled with each value, or with each element: the arbiter was frozen."""
        start = time.monotonic()
        keys, _ = get_key_value_sequence('disk ' + '  '.join(
            '$(%d)$' % i for i in range(200)) + 'oops,', '')
        self.assertEqual(1, len(keys))
        keys, _ = get_key_value_sequence(','.join('d%d$(%d)$' % (i, i) for i in range(200)) + ',,',
                                         '')
        self.assertEqual(200, len(keys))
        self.assertLess(time.monotonic() - start, 5)

    def test_invalid_ranges(self):
        for entry in ('eth[-]', 'eth[1-]', 'eth[-3]', 'eth[5-3]', 'eth[1,]', 'eth[1-2-3]',
                      'eth[1-3/]', 'eth[1-3/0]', 'eth[1-2]/[4-3]'):
            self.assertEqual((None, GET_KEY_VALUE_SEQUENCE_ERROR_NODE),
                             get_key_value_sequence(entry, '1'), entry)

    def test_invalid_range_in_the_configuration(self):
        self.load("""
define host{
    use                 gen-host
    host_name           h1
    _PORTS              eth[5-3]
}
define service{
    use                 gen-service
    host_name           h1
    service_description Port $KEY$
    duplicate_foreach   _PORTS
}
""")
        self.assert_refused('[host::h1]', "'_PORTS'", 'eth[5-3]')


class TestDoubtfulLists(ConfFromText):
    """What is probably a mistake gives a warning, and the services are still created."""

    def warnings(self, disks, check='check!$VALUE$', service='', host=''):
        self.load("""
define host{
    name                tpl
    register            0
    _DISKS              a$(1)$,b$(2)$
}
define host{
    use                 tpl,gen-host
    host_name           h1
    _DISKS              %s
    %s
}
define service{
    use                 gen-service
    host_name           h1
    service_description disk $KEY$
    duplicate_foreach   _disks
    check_command       %s
    %s
}
""" % (disks, host, check, service))
        self.assert_correct()
        return [line.split('[host::h1] ')[1] for line in self.logs().splitlines()
                if 'WARNING' in line and 'DISKS' in line]

    def test_good_lists(self):
        for disks in ('a$(1)$', 'a$(1)$$(2)$', 'a$(1)$ $(2)$ , b $(3)$', 'a$(x,(y) $USER1$)$',
                      'a$($HOSTADDRESS$)$$($USER1$)$', 'a$()$', '[C]$(1)$', 'a[1-2]$(1)$'):
            with self.subTest(disks=disks):
                self.assertEqual([], self.warnings(disks))
        self.assertEqual([], self.warnings('a$(1)$$(2)$', 'check!$VALUE1$!$VALUE2$'))
        self.assertEqual([], self.warnings('a,b', 'check!$KEY$'))
        self.assertEqual([], self.warnings('a,b', service='default_value 5'))

    def test_plus(self):
        warning, = self.warnings('+c$(3)$')
        self.assertIn("the '+' of _DISKS", warning)
        self.assertIn('write the whole list', warning)
        self.assertEqual(['disk +c'], self.names(self.conf.services))
        warning, = self.warnings('c$(3)$', host='_!DISKS +d')
        self.assertIn("the '+' of _!DISKS", warning)

    def test_value_not_closed(self):
        for disks, element in (('a$(1)$,b$(2', 'b$(...'), ('b(2)$', 'b(...'),
                               ('b$(2)', 'b$(...'),
                               # The next element is lost
                               ('a$(1, b$(2)$', 'a$(...'),
                               ('a$(1)$$(2$, b$(3)$', 'a$(...'),
                               ('a$(1)$ b$(2)$, c$(3)$', 'a$(...'),
                               ('$(1)$', '$(...')):
            with self.subTest(disks=disks):
                warning, = self.warnings(disks)
                self.assertIn("'%s' in _DISKS is not well written" % element, warning)

    def test_missing_value(self):
        warning, = self.warnings('a$(1)$,b,c[1-2]')
        self.assertIn("the service 'disk $KEY$' uses $VALUE$, but these keys of _DISKS do not "
                      "give it: b, c[1-2]", warning)
        warning, = self.warnings('a$(1)$$(2)$,b', 'check!$VALUE1$!$VALUE2$', 'default_value 5')
        self.assertIn("uses $VALUE2$, but these keys of _DISKS do not give it: b", warning)
        # Not for a key that is excluded
        self.assertEqual([], self.warnings('a$(1)$,b', host='_!DISKS b'))

    def test_one_warning_for_several_services(self):
        warning, = self.warnings('a$(1', service="""
}
define service{
    use                 gen-service
    host_name           h1
    service_description inodes $KEY$
    duplicate_foreach   _disks
    check_command       check!$VALUE$
""")
        self.assertIn('is not well written', warning)


if __name__ == '__main__':
    unittest.main()
