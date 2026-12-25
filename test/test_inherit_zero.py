#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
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

#
# The values 0 of a template are values: the hosts and services that use it must not
# get the default ones instead.
#

from shinken_test import *
from shinken.objects.host import Host, Hosts
from shinken.objects.service import Service, Services


class TestInheritZero(unittest.TestCase):

    def check(self, cls, items_cls, **identity):
        zeros = {'notifications_enabled': False, 'active_checks_enabled': False,
                 'passive_checks_enabled': False, 'flap_detection_enabled': False,
                 'check_interval': 0, 'notification_interval': 0, 'low_flap_threshold': 0}
        # Else this test would check nothing
        self.assertNotEqual([], [prop for prop in zeros if cls.properties[prop].default])

        zero = dict((prop, '0') for prop in zeros)
        items = items_cls([
            cls(dict(zero, name='zero', register='0')),
            cls({'name': 'son-of-zero', 'use': 'zero', 'register': '0'}),
            # The first template wins
            cls({'name': 'five', 'register': '0', 'check_interval': '5',
                 'notifications_enabled': '1'}),
            cls(dict(identity, use='son-of-zero,five'))])
        items.linkify_templates()
        items.apply_inheritance()
        items.fill_default()
        (item,) = items
        self.assertEqual(zeros, dict((prop, getattr(item, prop)) for prop in zeros))

    def test_host(self):
        self.check(Host, Hosts, host_name='srv-1')

    def test_service(self):
        self.check(Service, Services, host_name='srv-1', service_description='Load')


if __name__ == '__main__':
    unittest.main()
