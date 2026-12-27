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


class TestInvalidEntries(unittest.TestCase):

    def get_errors(self, *lines):
        tps = load(period('p', *lines))
        # The invalid hours are looked at in shinken.daterange
        with mock.patch('shinken.daterange.logger') as logger:
            correct, logs = get_logs(tps.is_correct)
        errors = [c[0][0] % c[0][1:] for c in logger.error.call_args_list] + logs['error']
        self.assertEqual(correct, not errors)
        return errors

    def test_invalid_hours(self):
        for hours, reason in (
                ('09:00-99', 'not a range of hours'),
                ('25:00-99:99', '25:00 is not a valid hour'),
                ('00:30-05:60', '05:60 is not a valid hour'),
                ('00:00-24:01', '24:01 is not a valid hour'),
                # Night hours: they were never valid, without a word
                ('22:00-06:00', '22:00-24:00 for this day and 00:00-06:00 for the next one'),
                # The second range was ignored
                ('09:00-12:00 14:00-18:00', 'separated by commas'),
                ('09:00-12:00,14:00-99:00', '99:00 is not a valid hour')):
            for days in ('monday', 'day 3', 'monday 3', 'august 3', 'monday 3 august',
                         'monday 1 august - tuesday 2 august', '2026-08-03'):
                with self.subTest('%s %s' % (days, hours)):
                    errors = self.get_errors('%s %s' % (days, hours))
                    self.assertEqual(2, len(errors), errors)
                    self.assertIn(reason, errors[0])
                    self.assertIn('[timeperiod::p]', errors[1])

    def test_valid_hours(self):
        # 00:00-00:00 comes from the sample configuration of Nagios
        self.assertEqual([], self.get_errors(
            'monday 00:00-24:00', 'tuesday 00:00-00:00', 'wednesday 00:00-07:30, 21:00-24:00',
            'july 4 00:00-00:00', '2026-02-01 - 2026-02-31 23:59-24:00'))

    def test_invalid_days(self):
        self.assertIn('2026-13-01 is not a valid date', self.get_errors(
            '2026-13-01 00:00-24:00')[0])
        self.assertIn('smarch is not a valid month', self.get_errors(
            'monday 1 smarch - tuesday 2 april 00:00-24:00')[0])
        for days in ('day 0', 'monday 0', 'july 0 - 5', 'monday 0 july'):
            with self.subTest(days):
                self.assertIn('0 is not a valid day', self.get_errors(days + ' 00:00-24:00')[0])

    def test_unknown_template(self):
        correct, logs = get_logs(load(period('p', 'use nowhere', 'monday 00:00-24:00')).is_correct)
        self.assertTrue(correct)
        self.assertEqual(1, len(logs['warning']))
        self.assertIn("unknown template ('nowhere')", logs['warning'][0])

    def test_dash_without_spaces(self):
        # A ValueError stopped the arbiter on this one
        tps = load(period('p', 'day 1-5 00:00-24:00', 'monday 00:00-24:00'))
        correct, logs = get_logs(tps.is_correct)
        self.assertTrue(correct)
        self.assertEqual(1, len(logs['warning']))
        self.assertIn('day 1-5 00:00-24:00', logs['warning'][0])


if __name__ == '__main__':
    unittest.main()
