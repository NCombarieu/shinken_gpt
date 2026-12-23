#!/usr/bin/env python

# How the configuration files are cut into objects and parameters.

from conf_from_text import ConfFromText, unittest


class TestContinuationLines(ConfFromText):

    def command_line(self, value):
        self.load("define command{\n command_name c\n command_line %s\n}\n"
                  "define command{\n command_name after\n command_line after\n}\n" % value)
        self.assert_correct()
        self.assertEqual('after', self.conf.commands.find_by_name('after').command_line)
        return self.conf.commands.find_by_name('c').command_line

    def test_value_ending_with_a_backslash_and_letters(self):
        for end in (r'\s', r'\ss', r'\d', r'\\s', r'C:\data\s'):
            value = '/bin/true -r foo' + end
            self.assertEqual(value, self.command_line(value))

    def test_continuation_line(self):
        for end in ('\\', '\\   ', '\\ ; comment'):
            self.assertEqual('/bin/true -a -b',
                             self.command_line('/bin/true -a %s\n     -b' % end))


if __name__ == '__main__':
    unittest.main()
