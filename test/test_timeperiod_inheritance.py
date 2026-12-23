#!/usr/bin/env python
# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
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
# This file is used to test reading and processing of config files
#

from __future__ import print_function
from __future__ import absolute_import
from shinken_test import *
from test_timeperiod_config import load, period, template, at, get_logs, Timeperiod


class TestConfig(ShinkenTest):
    
    def setUp(self):
        self.setup_with_file('etc/shinken_timeperiod_inheritance.cfg')
    
    
    def test_dummy(self):
        #
        # Config is not correct because of a wrong relative path
        # in the main config file
        #
        print("Get the Timeperiods")
        now = time.time()
        tp = self.sched.timeperiods.find_by_name("24x7")
        print("TP", tp.__dict__)
        
        # sunday should be inherited from templates
        print("Check for sunday in the timeperiod")
        got_sunday = False
        for dr in tp.dateranges:
            print(dr.__dict__)
            if hasattr(dr, 'day') and dr.day == 'sunday':
                got_sunday = True
        self.assertEqual(True, got_sunday)


class TestExcludeInheritance(unittest.TestCase):

    # Two days without anything, and a break
    PERIODS = (period('may1', 'may 1 00:00-24:00') + period('may8', 'may 8 00:00-24:00') +
               period('noon', 'friday 12:00-14:00'))

    def get_excludes(self, text, name='p'):
        tps = load(self.PERIODS + text)
        correct, logs = get_logs(tps.is_correct)
        self.assertTrue(correct)
        self.assertEqual({'warning': [], 'error': []}, logs)
        return [tp.get_name() for tp in tps.find_by_name(name).exclude]

    def test_unknown_period(self):
        """The configuration is still accepted, but the check of the configuration tells where"""
        text = period('p', 'friday 08:00-18:00', 'exclude noon, holidais')
        tps = load(text + self.PERIODS)
        correct, logs = get_logs(tps.is_correct)
        self.assertTrue(correct)
        self.assertEqual([], logs['error'])
        self.assertEqual(1, len(logs['warning']))
        for expected in ('[timeperiod::p]', "unknown timeperiod 'holidais'", 'test.cfg:1'):
            self.assertIn(expected, logs['warning'][0])
        self.assertEqual(['noon'], [tp.get_name() for tp in tps.find_by_name('p').exclude])

    def test_inherited(self):
        text = self.PERIODS + template('tpl', 'friday 08:00-18:00', 'exclude may1') + period(
            'p', 'use tpl')
        p = load(text).find_by_name('p')
        self.assertEqual(['may1'], [tp.get_name() for tp in p.exclude])
        # These two days are Fridays
        self.assertFalse(p.is_time_valid(at(2026, 5, 1, 10)))
        self.assertTrue(p.is_time_valid(at(2026, 5, 8, 10)))

    def test_not_inherited(self):
        self.assertEqual([], self.get_excludes(period('p', 'friday 08:00-18:00')))
        self.assertEqual([], self.get_excludes(template('tpl', 'friday 08:00-18:00') +
                                               period('p', 'use tpl')))
        self.assertEqual(['noon'], self.get_excludes(template('tpl', 'friday 08:00-18:00') +
                                                     period('p', 'use tpl', 'exclude noon')))

    def test_overridden(self):
        tpl = template('tpl', 'friday 08:00-18:00', 'exclude may1,may8')
        self.assertEqual(['noon'], self.get_excludes(tpl + period('p', 'use tpl', 'exclude noon')))
        self.assertEqual([], self.get_excludes(tpl + period('p', 'use tpl', 'exclude null')))

    def test_added(self):
        tpl = template('tpl', 'friday 08:00-18:00', 'exclude may1')
        self.assertEqual(['may1', 'may8', 'noon'], sorted(self.get_excludes(
            tpl + period('p', 'use tpl', 'exclude +noon, may8'))))
        # Nothing to add to
        self.assertEqual(['noon'], self.get_excludes(
            period('p', 'friday 08:00-18:00', 'exclude +noon')))

    def test_three_levels(self):
        base = template('base', 'friday 08:00-18:00', 'exclude may1')
        p = period('p', 'use tpl')
        self.assertEqual(['may1'], self.get_excludes(base + template('tpl', 'use base') + p))
        self.assertEqual(['may8'], self.get_excludes(
            base + template('tpl', 'use base', 'exclude may8') + p))
        for text in (template('tpl', 'use base', 'exclude +may8') + p,
                     template('tpl', 'use base') + period('p', 'use tpl', 'exclude +may8')):
            self.assertEqual(['may1', 'may8'], sorted(self.get_excludes(base + text)))

    def test_two_templates(self):
        text = template('a', 'friday 08:00-18:00') + template('b', 'exclude may8') + template(
            'c', 'exclude noon')
        self.assertEqual(['may8'], self.get_excludes(text + period('p', 'use a,b,c')))
        self.assertEqual(['noon'], self.get_excludes(text + period('p', 'use c,b,a')))


class TestDaysInheritance(unittest.TestCase):

    def get_days(self, text, name='p'):
        """day -> hours, the days of 'name' once everything is inherited"""
        res = {}
        for dr in load(text).find_by_name(name).dateranges:
            self.assertNotIn(dr.day, res)
            res[dr.day] = dr.other
        return res

    def test_three_levels(self):
        text = (template('base', 'monday 01:00-02:00', 'sunday 01:00-02:00') +
                template('tpl', 'use base', 'tuesday 03:00-04:00', 'sunday 03:00-04:00') +
                period('p', 'use tpl', 'wednesday 05:00-06:00'))
        self.assertEqual({'monday': '01:00-02:00', 'tuesday': '03:00-04:00',
                          'wednesday': '05:00-06:00', 'sunday': '03:00-04:00'},
                         self.get_days(text))

    def test_the_period_overrides_its_template(self):
        text = template('tpl', 'monday 00:00-24:00', 'tuesday 00:00-24:00') + period(
            'p', 'use tpl', 'monday 09:00-18:00')
        self.assertEqual({'monday': '09:00-18:00', 'tuesday': '00:00-24:00'}, self.get_days(text))

    def test_the_first_template_wins(self):
        text = (template('a', 'monday 01:00-02:00') + template('base', 'friday 03:00-04:00') +
                template('b', 'use base', 'monday 05:00-06:00', 'tuesday 05:00-06:00') +
                template('c', 'use base', 'friday 07:00-08:00'))
        self.assertEqual({'monday': '01:00-02:00', 'tuesday': '05:00-06:00',
                          'friday': '03:00-04:00'},
                         self.get_days(text + period('p', 'use a,b,c')))

    def test_dates_are_overridden_too(self):
        text = template('tpl', 'may 1 00:00-24:00', 'may 8 00:00-24:00') + period(
            'p', 'use tpl', 'may  1 09:00-18:00', 'may 1 / 2 20:00-21:00')
        p = load(text).find_by_name('p')
        self.assertFalse(p.is_time_valid(at(2026, 5, 1, 8)))
        self.assertTrue(p.is_time_valid(at(2026, 5, 1, 10)))
        self.assertTrue(p.is_time_valid(at(2026, 5, 8, 8)))

    def test_loop_in_templates(self):
        # It is a configuration error, reported later: just stop here
        a, b, p = [Timeperiod({day: '01:00-02:00'}) for day in ('monday', 'tuesday', 'friday')]
        a.templates, b.templates, p.templates = [b], [a], [a]
        p.get_unresolved_properties_by_inheritance(None)
        self.assertEqual(['friday 01:00-02:00', 'monday 01:00-02:00', 'tuesday 01:00-02:00'],
                         p.unresolved)


if __name__ == '__main__':
    unittest.main()
