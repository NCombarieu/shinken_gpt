#!/usr/bin/env python
"""Compare the searches of the timeperiods with a brute force one, minute by minute.

The oracle does not use the code of Shinken: a period is described here with its configuration
entries and, for each entry, with a function which says if a day is in it. The weeks are chosen
for what goes wrong there: both changes of the clock in Europe/Paris and the end of a year.
"""

import datetime
import os
import time
import unittest
from contextlib import contextmanager
from functools import lru_cache

import shinken_test  # noqa: F401  (sets up sys.path)
from shinken.objects.timeperiod import Timeperiod
from test_daterange_recurring import is_last_day, nth

WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')


@contextmanager
def timezone(name):
    before = os.environ.get('TZ')
    os.environ['TZ'] = name
    time.tzset()
    try:
        yield
    finally:
        if before is None:
            del os.environ['TZ']
        else:
            os.environ['TZ'] = before
        time.tzset()
        get_minutes.cache_clear()


def weekdays(first, last, hours):
    return [(WEEKDAYS[n], lambda d, n=n: d.weekday() == n, hours) for n in range(first, last + 1)]


# name -> [(days in the configuration, same in Python, hours)]
PERIODS = {
    '24x7': weekdays(0, 6, '00:00-24:00'),
    'workhours': weekdays(0, 4, '09:00-18:00'),
    'half_days': weekdays(0, 6, '00:00-12:00,12:00-24:00'),
    'nights': weekdays(0, 6, '00:00-07:30,21:00-24:00'),
    'sunday_morning': weekdays(6, 6, '02:00-02:59,04:00-05:00'),
    'days_of_month': [
        ('day 1', lambda d: d.day == 1, '00:00-06:00'),
        ('day -1', is_last_day, '18:00-24:00'),
        ('day 25 - 5', lambda d: d.day >= 25 or d.day <= 5, '10:00-11:00')],
    'weekdays_of_month': [
        ('sunday -1', lambda d: d.weekday() == 6 and (d + datetime.timedelta(7)).day <= 7,
         '00:00-24:00'),
        ('monday 5', lambda d: nth(d, 0) == 5, '08:00-20:00'),
        ('thursday 1 - friday 1', lambda d: nth(d, 3) == 1 or d.weekday() == 4 and 2 <= d.day <= 8,
         '12:00-13:30')],
    'dates': [
        ('january 1', lambda d: (d.month, d.day) == (1, 1), '00:00-24:00'),
        ('november 1', lambda d: (d.month, d.day) == (11, 1), '00:00-24:00'),
        ('december 25', lambda d: (d.month, d.day) == (12, 25), '00:00-24:00'),
        ('sunday -1 march', lambda d: d.month == 3 and d.weekday() == 6 and d.day >= 25,
         '00:00-24:00')],
    'winter_break': [
        ('december 24 - january 2', lambda d: (d.month, d.day) >= (12, 24) or
         (d.month, d.day) <= (1, 2), '08:00-24:00')],
    'one_shot': [
        ('2026-10-24 - 2026-10-26', lambda d: datetime.date(2026, 10, 24) <= d <=
         datetime.date(2026, 10, 26), '00:00-24:00'),
        ('2026-12-31 - 2027-01-01', lambda d: d in (datetime.date(2026, 12, 31),
                                                    datetime.date(2027, 1, 1)), '20:00-24:00')],
    'rotations': [
        ('2026-10-01 / 7', lambda d: (d - datetime.date(2026, 10, 1)).days % 7 == 0,
         '00:00-24:00'),
        ('2026-10-26 - 2027-03-29 / 2', lambda d: datetime.date(2026, 10, 26) <= d <=
         datetime.date(2027, 3, 29) and (d - datetime.date(2026, 10, 26)).days % 2 == 0,
         '09:00-12:00'),
        # From the 20th of this month or of the previous one
        ('day 20 - 10 / 3', lambda d: d.day >= 20 and (d.day - 20) % 3 == 0 or d.day <= 10 and
         (d - (d - datetime.timedelta(10)).replace(day=20)).days % 3 == 0, '20:00-24:00')],
}

# Periods (made of the ones above) with their excludes
EXCLUDES = {
    'workhours': (['dates'], ['dates', 'one_shot', 'weekdays_of_month'], ['half_days'],
                  ['winter_break', 'sunday_morning']),
    '24x7': ([], ['workhours', 'nights'], ['one_shot', 'winter_break', 'dates'],
             ['weekdays_of_month', 'days_of_month', 'sunday_morning']),
    'half_days': (['nights', 'winter_break'],),
    'nights': (['rotations'], ['half_days', 'one_shot'], ['weekdays_of_month', 'dates']),
    'days_of_month': (['workhours'], ['nights', 'dates']),
    'one_shot': (['nights', 'days_of_month'],),
    'rotations': (['dates', 'nights'],),
}

# First day (included) and last day (excluded)
WEEKS = {
    'end of the summer time': ((2026, 10, 23), (2026, 11, 3)),
    'end of the year': ((2026, 12, 23), (2027, 1, 4)),
    'start of the summer time': ((2027, 3, 26), (2027, 4, 5)),
}


def get_clock(t):
    """Day and seconds from the morning, on the clock on the wall"""
    now = time.localtime(t)
    return datetime.date(*now[:3]), now.tm_hour * 3600 + now.tm_min * 60 + now.tm_sec


@lru_cache(maxsize=None)
def get_minutes(first_day, last_day):
    """All the minutes of these days, and what the clock shows"""
    first, last = [int(time.mktime(day + (0, 0, 0, 0, 0, -1))) for day in (first_day, last_day)]
    return range(first, last, 60), [get_clock(t) for t in range(first, last, 60)]


class Oracle(object):
    """Valid times of a period, only from the clock on the wall"""

    def __init__(self, entries, excludes=()):
        self.excludes = [Oracle(PERIODS[exclude]) for exclude in excludes]
        self.entries = []
        for _, is_in, hours in entries:
            couples = [[int(hm[:2]) * 3600 + int(hm[3:]) * 60 for hm in couple.split('-')]
                       for couple in hours.split(',')]
            self.entries.append((is_in, couples))
        self.hours = {}

    def is_clock_valid(self, day, sec):
        if day not in self.hours:
            self.hours[day] = [couple for is_in, couples in self.entries if is_in(day)
                               for couple in couples]
        return (any(start <= sec <= end for start, end in self.hours[day]) and
                not any(exclude.is_clock_valid(day, sec) for exclude in self.excludes))

    def is_valid(self, t):
        return self.is_clock_valid(*get_clock(t))


def new_period(name, excludes=()):
    tp = Timeperiod()
    tp.timeperiod_name = name
    for days, _, hours in PERIODS[name]:
        tp.resolve_daterange(tp.dateranges, '%s %s' % (days, hours))
    assert len(tp.dateranges) == len(PERIODS[name]) and not tp.invalid_entries
    tp.exclude = [new_period(exclude) for exclude in excludes]
    return tp


class TestSearches(unittest.TestCase):

    def check(self, period, oracle, first_day, last_day):
        minutes, clocks = get_minutes(first_day, last_day)
        valid = [oracle.is_clock_valid(day, sec) for day, sec in clocks]

        # For each minute, the next one which is valid and the next one which is not
        following = {True: [None] * len(valid), False: [None] * len(valid)}
        for wanted, res in following.items():
            for n in reversed(range(len(valid))):
                res[n] = n if valid[n] == wanted else res[n + 1] if n + 1 < len(valid) else None

        changes = [n for n in range(1, len(valid)) if valid[n] != valid[n - 1]]
        near_changes = {n + m for n in changes for m in (-1, 0, 1) if n + m < len(valid)}

        for n in sorted(near_changes | set(range(0, len(valid), 61))):
            self.assertEqual(valid[n], period.is_time_valid(minutes[n]), time.ctime(minutes[n]))

        for n in sorted(near_changes | set(range(0, len(valid), 307))):
            t = minutes[n]
            for wanted, search in ((True, period.get_next_valid_time_from_t),
                                   (False, period.get_next_invalid_time_from_t)):
                found = search(t)
                msg = '%s from %s: %s' % ('valid' if wanted else 'invalid', time.ctime(t),
                                          found and time.ctime(found))
                minute = following[wanted][n]
                if minute is None:
                    # Nothing in these weeks
                    self.assertTrue(found is None or found > minutes[-1], msg)
                    continue
                # Exact to the second, and no minute before it
                self.assertIsNotNone(found, msg)
                self.assertTrue(t <= found <= minutes[minute], msg)
                self.assertEqual(wanted, oracle.is_valid(found), msg)
                if found > t:
                    self.assertNotEqual(wanted, oracle.is_valid(found - 1), msg)

    def test_each_entry(self):
        with timezone('Europe/Paris'):
            for name in PERIODS:
                for days in WEEKS.values():
                    for n, daterange in enumerate(new_period(name).dateranges):
                        entry = PERIODS[name][n]
                        with self.subTest(entry[0], first_day=days[0]):
                            self.check(daterange, Oracle([entry]), *days)

    def test_periods_with_excludes(self):
        with timezone('Europe/Paris'):
            for name, all_excludes in EXCLUDES.items():
                for excludes in all_excludes:
                    for days in WEEKS.values():
                        with self.subTest(name, excludes=excludes, first_day=days[0]):
                            self.check(new_period(name, excludes),
                                       Oracle(PERIODS[name], excludes), *days)

    def test_another_time_zone(self):
        # Other dates and another hour for the changes of the clock
        with timezone('America/New_York'):
            for name in ('workhours', 'nights', 'sunday_morning', 'half_days'):
                for days in (((2026, 3, 6), (2026, 3, 10)), ((2026, 10, 30), (2026, 11, 3))):
                    with self.subTest(name, first_day=days[0]):
                        self.check(new_period(name), Oracle(PERIODS[name]), *days)


if __name__ == '__main__':
    unittest.main()
