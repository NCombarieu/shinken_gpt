#!/usr/bin/env python
"""From the configuration text of the timeperiods to the valid times."""

import glob
import os
import time
import unittest
from unittest import mock

import shinken_test  # noqa: F401  (sets up sys.path)
from shinken.objects.config import Config
from shinken.objects.timeperiod import Timeperiod, Timeperiods

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(text):
    """The Timeperiods of a configuration text, built like the arbiter does"""
    conf = Config()
    raw = conf.read_config_buf('# IMPORTEDFROM=test.cfg\n' + text)
    tps = Timeperiods([Timeperiod(params) for params in raw['timeperiod']])
    tps.linkify_templates()
    tps.apply_inheritance()
    tps.explode()
    tps.remove_templates()
    tps.linkify()
    return tps


def period(name, *lines):
    return 'define timeperiod {\n timeperiod_name %s\n %s\n}\n' % (name, '\n '.join(lines))


def template(name, *lines):
    return 'define timeperiod {\n name %s\n register 0\n %s\n}\n' % (name, '\n '.join(lines))


def at(*date):
    return time.mktime((date + (0, 0, 0, 0))[:6] + (0, 0, -1))


def get_logs(func):
    """Run a function, return its result and its logs by level"""
    with mock.patch('shinken.objects.timeperiod.logger') as logger:
        res = func()
    return res, dict((level, [c[0][0] % c[0][1:] for c in getattr(logger, level).call_args_list])
                     for level in ('warning', 'error'))


class TestEntriesWithTheSameFirstWord(unittest.TestCase):

    def assert_valid_days(self, tp, *days):
        """Only these days of 2026 are valid"""
        valid = []
        for n in range(1, 366):
            noon = time.localtime(at(2026, 1, n, 12))
            if tp.is_time_valid(time.mktime(noon)):
                valid.append((noon.tm_mon, noon.tm_mday))
        self.assertEqual(list(days), valid)

    def test_dates_of_the_same_month(self):
        tps = load(period('p', 'may 1 00:00-24:00', 'may 8 00:00-24:00',
                          'november 1 00:00-24:00', 'november 11 00:00-24:00'))
        self.assert_valid_days(tps.find_by_name('p'), (5, 1), (5, 8), (11, 1), (11, 11))

    def test_days_of_the_month(self):
        tp = load(period('p', 'day 1 00:00-24:00', 'day 15 00:00-24:00')).find_by_name('p')
        self.assert_valid_days(tp, *[(m, d) for m in range(1, 13) for d in (1, 15)])

    def test_weekdays_of_a_month(self):
        tp = load(period('p', 'monday -1 may 00:00-24:00',
                         'monday 1 september 00:00-24:00')).find_by_name('p')
        self.assert_valid_days(tp, (5, 25), (9, 7))

    def test_plain_weekday_and_weekday_of_a_month(self):
        tp = load(period('p', 'monday 09:00-10:00',
                         'monday 1 september 12:00-13:00')).find_by_name('p')
        self.assertTrue(tp.is_time_valid(at(2026, 9, 7, 9, 30)))
        self.assertTrue(tp.is_time_valid(at(2026, 9, 7, 12, 30)))
        self.assertFalse(tp.is_time_valid(at(2026, 9, 14, 12, 30)))

    def test_same_weekday_twice_the_last_one_wins(self):
        tps = load(period('p', 'monday 09:00-12:00', 'monday   14:00-18:00'))
        tp = tps.find_by_name('p')
        self.assertFalse(tp.is_time_valid(at(2026, 9, 7, 10)))
        self.assertTrue(tp.is_time_valid(at(2026, 9, 7, 15)))
        correct, logs = get_logs(tps.is_correct)
        self.assertTrue(correct)
        self.assertEqual(1, len(logs['warning']))
        self.assertIn('[timeperiod::p]', logs['warning'][0])
        self.assertIn('monday 09:00-12:00', logs['warning'][0])

    def test_last_value_wins_for_the_properties(self):
        tp = load(period('p', 'alias one', 'alias two', '_key a', '_key b',
                         'monday 09:00-10:00')).find_by_name('p')
        self.assertEqual('two', tp.alias)
        self.assertEqual({'_KEY': 'b'}, tp.customs)

    def test_shipped_configuration(self):
        text = ''
        for path in sorted(glob.glob(os.path.join(REPO, 'etc', 'timeperiods', '*.cfg'))):
            with open(path, encoding='utf-8') as f:
                text += f.read() + '\n'
        tps = load(text)
        correct, logs = get_logs(tps.is_correct)
        self.assertTrue(correct)
        self.assertEqual({'warning': [], 'error': []}, logs)
        workhours = tps.find_by_name('workhours')
        # Friday May 1st and 8th 2026, Sunday November 1st: ask also a year where it is a Monday
        for day in ((2026, 1, 1), (2026, 5, 1), (2026, 5, 8), (2026, 7, 14), (2026, 11, 11),
                    (2026, 12, 25), (2027, 11, 1)):
            self.assertFalse(workhours.is_time_valid(at(*(day + (12,)))), day)
        self.assertTrue(workhours.is_time_valid(at(2026, 4, 30, 12)))
        self.assertTrue(workhours.is_time_valid(at(2026, 11, 2, 12)))


if __name__ == '__main__':
    unittest.main()
