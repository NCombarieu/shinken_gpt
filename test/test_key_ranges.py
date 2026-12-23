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


if __name__ == '__main__':
    unittest.main()
