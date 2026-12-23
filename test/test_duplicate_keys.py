#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""A key written twice in a dictionary literal: the last one silently wins.

The properties of the objects and the columns of Livestatus are long literals
where this is easy to miss.
"""

import ast
import os
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def duplicate_keys(source):
    """``[(line, key)]`` of the constant keys which are already in the same literal."""
    duplicates = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            seen = set()
            for key in node.keys:
                if isinstance(key, ast.Constant):
                    if key.value in seen:
                        duplicates.append((key.lineno, key.value))
                    seen.add(key.value)
    return duplicates


class TestDuplicateKeys(unittest.TestCase):

    def test_detection(self):
        self.assertEqual([(2, 'a')], duplicate_keys("{'a': 1, 'b': {'a': 1},\n 'a': 2, **{}}"))

    def test_sources(self):
        found = []
        files = 0
        for directory in ('shinken', 'modules'):
            for root, _, names in os.walk(os.path.join(REPO, directory)):
                for name in names:
                    if name.endswith('.py'):
                        files += 1
                        path = os.path.join(root, name)
                        with open(path, encoding='utf-8') as handle:
                            found += [(os.path.relpath(path, REPO),) + duplicate
                                      for duplicate in duplicate_keys(handle.read())]
        self.assertGreater(files, 100)
        self.assertEqual([], found)


if __name__ == '__main__':
    unittest.main()
