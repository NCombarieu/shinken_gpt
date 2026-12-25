#!/usr/bin/env python

# Small functions of shinken.util

import io
import json
import os
import subprocess
import sys

from conf_from_text import ConfFromText, unittest
from shinken.util import jsonify_r, parse_memory_expr


class Sample(object):
    properties = {'value': None}

    def __init__(self, value):
        self.value = value


class TestUtilHelpers(unittest.TestCase):

    def test_parse_memory_expr(self):
        for expr, expected in ((None, None), ('100', 100), ('100K', 100 * 1024),
                               ('1.5M', 1.5 * 1024 ** 2), ('2G', 2 * 1024 ** 3),
                               ('2X', None), ('', None)):
            with self.subTest(expr=expr):
                self.assertEqual(expected, parse_memory_expr(expr))

    def test_print_on_each_kind_of_output(self):
        code = "from shinken.util import safe_print; safe_print('hôte', 'né\\udce9', 3)"
        for encoding, expected in (('utf-8', 'hôte né? 3\n'), ('UTF8', 'hôte né? 3\n'),
                                   ('ascii', 'h?te n?? 3\n'), ('latin-1', 'h?te n?? 3\n')):
            with self.subTest(encoding=encoding):
                output = subprocess.run(
                    [sys.executable, '-c', code], check=True, stdout=subprocess.PIPE,
                    env=dict(os.environ, PYTHONIOENCODING=encoding + ':strict')).stdout
                self.assertEqual(expected, output.decode(encoding))

    def test_jsonify_lists_that_cannot_be_sorted(self):
        for value in ([{'b': 1}, {'a': 2}], [None, 'a'], ['b', 1, 'a']):
            with self.subTest(value=value):
                self.assertEqual({'value': value}, jsonify_r(Sample(value)))
        res = jsonify_r(Sample({1, 'a'}))['value']
        self.assertEqual({1, 'a'}, set(res))
        self.assertEqual(2, len(res))

    def test_jsonify_sorted_lists(self):
        self.assertEqual({'value': [1, 2, 3]}, jsonify_r(Sample([3, 1, 2])))
        self.assertEqual({'value': ['a', 'b']}, jsonify_r(Sample({'b', 'a'})))


class TestDump(ConfFromText):

    def test_objects_are_sorted_by_name(self):
        self.load(''.join("define host{\n use gen-host\n host_name %s\n}\n" % name
                          for name in ('h2', 'h3', 'h1')))
        self.assert_correct()
        out = io.StringIO()
        self.conf.dump(out)
        hosts = json.loads(out.getvalue())['hosts']
        self.assertEqual(['h1', 'h2', 'h3'], [host['host_name'] for host in hosts])


if __name__ == '__main__':
    unittest.main()
