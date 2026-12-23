#!/usr/bin/env python
#
# Copyright (C) 2012:
#    Hartmut Goebel <h.goebel@crazy-compilers.com>
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Shinken is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with Shinken.  If not, see <http://www.gnu.org/licenses/>.
"""
Test libexec/external_mapping.py
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

external_mapping = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'libexec', 'external_mapping.py')


class TestExternalMapping(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)
        self.input_filename = os.path.join(self.directory, 'flat.txt')
        self.output_filename = os.path.join(self.directory, 'mapping.json')

    def __run(self, lines, *options, output_age=60):
        """
        Convert the lines, over an output file older than the input file.
        """
        with open(self.input_filename, 'w') as fd:
            fd.writelines(line + '\n' for line in lines)
        with open(self.output_filename, 'w') as fd:
            fd.write('"previous mapping"')
        input_time = os.path.getmtime(self.input_filename)
        os.utime(self.output_filename, (input_time - output_age, input_time - output_age))
        subprocess.run([sys.executable, external_mapping,
                        '--input', self.input_filename,
                        '--output', self.output_filename, *options], check=True)
        with open(self.output_filename) as fd:
            return json.load(fd)

    def test_simple(self):
        lines = [
            'myhost:vm1',
            'yourhost:vm1',
            'theirhost:xen3',
            ]
        result = self.__run(lines)
        self.assertEqual(result,
                         [[["host", "myhost"], ["host", "vm1"]],
                          [["host", "yourhost"], ["host", "vm1"]],
                          [["host", "theirhost"], ["host", "xen3"]]])

    def test_empty(self):
        lines = []
        result = self.__run(lines)
        self.assertEqual(result, [])

    def test_spaces_around_names(self):
        lines = [
            '   myhost   :    vm1   ',
            'yourhost :vm1',
            'theirhost:  xen3   ',
            ]
        result = self.__run(lines)
        self.assertEqual(result,
                         [[["host", "myhost"], ["host", "vm1"]],
                          [["host", "yourhost"], ["host", "vm1"]],
                          [["host", "theirhost"], ["host", "xen3"]]])

    def test_comment_line(self):
        lines = [
            'myhost:vm1',
            '# this is a comment',
            'yourhost:vm1',
            ]
        result = self.__run(lines)
        self.assertEqual(result,
                         [[["host", "myhost"], ["host", "vm1"]],
                          [["host", "yourhost"], ["host", "vm1"]]])

    def test_services(self):
        result = self.__run(['db1:db2'], '--type', 'service')
        self.assertEqual(result, [[["service", "db1"], ["service", "db2"]]])

    def test_output_newer_than_the_input_is_kept(self):
        result = self.__run(['myhost:vm1'], output_age=-60)
        self.assertEqual(result, 'previous mapping')


if __name__ == '__main__':
    unittest.main()
