#!/usr/bin/env python
"""Dateranges without year: they come back every month or every year, for ever.

One object is asked about every day of several years, in order then backward, like in a daemon
which runs for years. A new object for each question would hide what the object keeps.
"""

import datetime
import time
import unittest

import shinken_test  # noqa: F401  (sets up sys.path)
from shinken.objects.timeperiod import Timeperiod

MONDAY, TUESDAY, WEDNESDAY, THURSDAY = range(4)
FIRST = datetime.date(2025, 11, 1)
DAYS = [FIRST + datetime.timedelta(n) for n in range(3 * 366)]


def noon(day):
    return time.mktime(day.timetuple()) + 12 * 3600


def new_period(entry):
    tp = Timeperiod()
    tp.timeperiod_name = 'p'
    tp.resolve_daterange(tp.dateranges, entry + ' 00:00-24:00')
    assert len(tp.dateranges) == 1 and not tp.invalid_entries
    return tp


def nth(day, weekday):
    """2 if the day is the second of these weekdays in its month, 0 if it is another weekday"""
    return (day.day - 1) // 7 + 1 if day.weekday() == weekday else 0


def is_last_day(day):
    return (day + datetime.timedelta(1)).day == 1


def between(is_first, is_last):
    """Days from each first day to the next last day, both included"""
    valid, inside = set(), False
    for n in range(-400, len(DAYS)):
        day = FIRST + datetime.timedelta(n)
        inside = inside or is_first(day)
        if inside:
            valid.add(day)
        if inside and is_last(day):
            inside = False
    return valid


ENTRIES = {
    # Day of the month
    'day 1': lambda d: d.day == 1,
    'day -1': is_last_day,
    'day 10 - 20': lambda d: 10 <= d.day <= 20,
    'day 25 - 5': lambda d: d.day >= 25 or d.day <= 5,
    'day -1 - 5': lambda d: is_last_day(d) or d.day <= 5,
    # Weekday of the month
    'monday 1': lambda d: nth(d, MONDAY) == 1,
    'monday 3': lambda d: nth(d, MONDAY) == 3,
    'monday 5': lambda d: nth(d, MONDAY) == 5,
    'thursday -1': lambda d: nth(d, THURSDAY) and (d + datetime.timedelta(7)).day <= 7,
    'monday 4 - thursday 1': between(lambda d: nth(d, MONDAY) == 4,
                                     lambda d: nth(d, THURSDAY) == 1),
    # Without fifth Tuesday, up to the end of the month
    'monday 3 - tuesday 5': between(lambda d: nth(d, MONDAY) == 3,
                                    lambda d: nth(d, TUESDAY) == 5 or is_last_day(d)),
    # Date of the year
    'july 14': lambda d: (d.month, d.day) == (7, 14),
    'february -1': lambda d: d.month == 2 and is_last_day(d),
    'july 10 - 20': lambda d: d.month == 7 and 10 <= d.day <= 20,
    'july 1 - august 31': lambda d: d.month in (7, 8),
    'december 24 - january 2': lambda d: (d.month, d.day) >= (12, 24) or (d.month, d.day) <= (1, 2),
    'december 20 - january 5': lambda d: (d.month, d.day) >= (12, 20) or (d.month, d.day) <= (1, 5),
    # Weekday of a month of the year
    'monday 1 september': lambda d: d.month == 9 and nth(d, MONDAY) == 1,
    'monday 5 august': lambda d: d.month == 8 and nth(d, MONDAY) == 5,
    'thursday 5 november': lambda d: d.month == 11 and nth(d, THURSDAY) == 5,
    'wednesday 1 november - monday 1 march': between(
        lambda d: d.month == 11 and nth(d, WEDNESDAY) == 1,
        lambda d: d.month == 3 and nth(d, MONDAY) == 1),
}


class TestRecurringDaterange(unittest.TestCase):

    def test_same_object_for_years(self):
        for entry, expected in ENTRIES.items():
            if not callable(expected):
                expected = expected.__contains__
            valid = [d for d in DAYS if expected(d)]
            tp = new_period(entry)
            with self.subTest(entry):
                self.assertEqual(valid, [d for d in DAYS if tp.is_time_valid(noon(d))])
                backward = [d for d in reversed(DAYS) if tp.is_time_valid(noon(d))]
                self.assertEqual(valid, backward[::-1])

    def test_next_valid_day(self):
        for entry, expected in ENTRIES.items():
            if not callable(expected):
                expected = expected.__contains__
            tp = new_period(entry)
            with self.subTest(entry):
                for day in DAYS[:2 * 366:7]:
                    later = [day + datetime.timedelta(n) for n in range(366)]
                    want = next((d for d in later if expected(d)), None)
                    got = tp.get_next_valid_time_from_t(noon(day))
                    if got is not None:
                        got = datetime.date.fromtimestamp(got)
                    self.assertEqual(want, got, 'from %s' % day)

    def test_nothing_is_kept_in_the_object(self):
        for entry in ENTRIES:
            daterange = new_period(entry).dateranges[0]
            before = dict(daterange.__dict__)
            for day in DAYS[::50]:
                daterange.get_start_and_end_time(noon(day))
            self.assertEqual(before, daterange.__dict__, entry)

    def test_fifth_weekday_does_not_exist(self):
        # The next fifth Thursday of November is in 2028
        tp = new_period('thursday 5 november')
        self.assertFalse(tp.is_time_valid(noon(datetime.date(2026, 11, 26))))
        self.assertIsNone(tp.get_next_valid_time_from_t(noon(datetime.date(2026, 1, 1))))
        t = noon(datetime.date(2026, 11, 26))
        self.assertEqual(t, tp.get_next_invalid_time_from_t(t))


if __name__ == '__main__':
    unittest.main()
