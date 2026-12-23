#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#     Gabes Jean, naparuba@gmail.com
#     Gerhard Lausser, Gerhard.Lausser@consol.de
#     Gregory Starck, g.starck@gmail.com
#     Hartmut Goebel, h.goebel@goebel-consult.de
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

import time
import calendar
import datetime
import re

from shinken.util import get_sec_from_morning, get_day, get_next_day, get_start_of_day
from shinken.log import logger

# A search goes from day to day, and gives up after one year
MAX_SEARCH_DAYS = 366


# Get the day number (like 27 in July Tuesday 27 2010 for call:
# 2010, July, Tuesday, -1 (last Tuesday of July 2010)
def find_day_by_weekday_offset(year, month, weekday, offset):
    # get the id of the weekday (1 for Tuesday)
    weekday_id = Daterange.get_weekday_id(weekday)
    if weekday_id is None:
        return None

    # same for month
    month_id = Daterange.get_month_id(month)
    if month_id is None:
        return None

    # thanks calendar :)
    (first_weekday, days_in_month) = calendar.monthrange(year, month_id)
    if offset > 0:
        day = 1 + (weekday_id - first_weekday) % 7 + 7 * (offset - 1)
    else:
        # -1 is the last one: look from the end of the month
        last_weekday = first_weekday + days_in_month - 1
        day = days_in_month - (last_weekday - weekday_id) % 7 + 7 * (offset + 1)
    if offset == 0 or not 1 <= day <= days_in_month:
        return None
    return day


def find_day_by_offset(year, month, offset):
    # These days are in all the months. The holidays are asked again and again: be quick.
    if 0 < offset <= 28:
        return offset
    month_id = Daterange.get_month_id(month)
    if month_id is None:
        return None
    (tmp, days_in_month) = calendar.monthrange(year, month_id)
    if offset >= 0:
        return min(offset, days_in_month)
    else:
        return max(1, days_in_month + offset + 1)


# Split the day of t in parts during which the clock runs without any jump: a list of (first
# second, last second, seconds from the morning on the clock at the first second).
# There is only one part, except the days when the daylight saving time starts or ends.
def get_day_parts(t):
    first = get_day(t)
    last = get_next_day(t) - 1
    if last - first == 86399:
        return [(first, last, 0)]
    # Look for the last second before the change
    before, after = first, last
    while after - before > 1:
        middle = (before + after) // 2
        if time.localtime(middle).tm_gmtoff == time.localtime(first).tm_gmtoff:
            before = middle
        else:
            after = middle
    return [(first, before, get_sec_from_morning(first)),
            (after, last, get_sec_from_morning(after))]


class Timerange(object):

    # entry is like 00:00-24:00
    def __init__(self, entry):
        self.entry = entry
        pattern = r'(\d\d):(\d\d)-(\d\d):(\d\d)'
        m = re.fullmatch(pattern, entry)
        self.is_valid = m is not None
        if self.is_valid:
            self.hstart, self.mstart, self.hend, self.mend = map(int, m.groups())

    def __str__(self):
        return str(self.__dict__)

    def get_sec_from_morning(self):
        return self.hstart * 3600 + self.mstart * 60

    def get_end_sec_from_morning(self):
        return self.hend * 3600 + self.mend * 60

    def get_first_sec_out_from_morning(self):
        # If start at 0:0, the min out is the end
        if self.hstart == 0 and self.mstart == 0:
            return self.hend * 3600 + self.mend * 60
        return 0

    def is_time_valid(self, t):
        sec_from_morning = get_sec_from_morning(t)
        return (self.is_valid and
                self.hstart * 3600 + self.mstart * 60 <=
                sec_from_morning <=
                self.hend * 3600 + self.mend * 60)

    def is_correct(self):
        if not self.is_valid:
            logger.error("Error: '%s' is not a range of hours like 09:00-12:00. Several ranges "
                         "are separated by commas", self.entry)
            return False
        for hour, minute in ((self.hstart, self.mstart), (self.hend, self.mend)):
            if minute > 59 or hour * 60 + minute > 24 * 60:
                logger.error("Error: %02d:%02d is not a valid hour in '%s'",
                             hour, minute, self.entry)
                return False
        # 00:00-00:00 is allowed: "never in this day" in a lot of Nagios configurations
        if self.get_sec_from_morning() > self.get_end_sec_from_morning():
            logger.error("Error: '%s' ends before its start. For hours over midnight write two "
                         "ranges, %02d:%02d-24:00 for this day and 00:00-%02d:%02d for the next "
                         "one", self.entry, self.hstart, self.mstart, self.hend, self.mend)
            return False
        return True



""" TODO: Add some comment about this class for the doc"""
class Daterange(object):

    weekdays = {  # NB : 0 based : 0 == monday
        'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
        'friday': 4, 'saturday': 5, 'sunday': 6
    }
    months = {  # NB : 1 based : 1 == january..
        'january': 1, 'february': 2, 'march': 3, 'april': 4, 'may': 5,
        'june': 6, 'july': 7, 'august': 8, 'september': 9,
        'october': 10, 'november': 11, 'december': 12
    }
    rev_weekdays = dict((v, k) for k, v in weekdays.items())
    rev_months = dict((v, k) for k, v in months.items())

    # One day out of N from the start of the range: "day 1 - 15 / 5" is the 1st, 6th and 11th
    skip_interval = 0

    def __init__(self, syear, smon, smday, swday, swday_offset,
                 eyear, emon, emday, ewday, ewday_offset, skip_interval, other):
        self.syear = int(syear)
        self.smon = smon
        self.smday = int(smday)
        self.swday = swday
        self.swday_offset = int(swday_offset)
        self.eyear = int(eyear)
        self.emon = emon
        self.emday = int(emday)
        self.ewday = ewday
        self.ewday_offset = int(ewday_offset)
        self.skip_interval = int(skip_interval)
        self.other = other
        self.timeranges = []

        for timeinterval in other.split(','):
            self.timeranges.append(Timerange(timeinterval.strip()))

    def __str__(self):
        return ''  # str(self.__dict__)


    def is_correct(self):
        # Check them all, to give all the errors at once
        return all([tr.is_correct() for tr in self.timeranges])

    @classmethod
    def get_month_id(cls, month):
        return Daterange.months[month]

    @classmethod
    def get_month_by_id(cls, month_id):
        return Daterange.rev_months[month_id]

    @classmethod
    def get_weekday_id(cls, weekday):
        return Daterange.weekdays[weekday]

    @classmethod
    def get_weekday_by_id(cls, weekday_id):
        return Daterange.rev_weekdays[weekday_id]

    def get_days(self, now):
        """First and last day of the range, as (year, month, day) couples.

        If the range comes back, it is the one which contains the day of ``now`` (a struct_time)
        or, without it, the next one. None if there is no such day in the next months.
        """
        raise NotImplementedError()

    def get_start_and_end_time(self, ref=None):
        """First and last second of the days given by :meth:`get_days`, or (None, None)"""
        days = self.get_days(time.localtime(ref))
        if days is None:
            return (None, None)
        (syear, smon, smday), (eyear, emon, emday) = days
        return (int(get_start_of_day(syear, smon, smday)),
                int(get_start_of_day(eyear, emon, emday + 1)) - 1)

    def is_time_valid(self, t):
        # print "****Look for time valid for", time.asctime(time.localtime(t))
        if self.is_time_day_valid(t):
            # print "is time day valid"
            for tr in self.timeranges:
                # print tr, "is valid?", tr.is_time_valid(t)
                if tr.is_time_valid(t):
                    # print "return True"
                    return True
        return False

    def get_min_sec_from_morning(self):
        mins = []
        for tr in self.timeranges:
            mins.append(tr.get_sec_from_morning())
        return min(mins)

    def get_min_sec_out_from_morning(self):
        mins = []
        for tr in self.timeranges:
            mins.append(tr.get_first_sec_out_from_morning())
        return min(mins)

    def get_min_from_t(self, t):
        if self.is_time_valid(t):
            return t
        t_day_epoch = get_day(t)
        tr_mins = self.get_min_sec_from_morning()
        return t_day_epoch + tr_mins

    def is_time_day_valid(self, t):
        now = time.localtime(t)
        days = self.get_days(now)
        if days is None or not days[0] <= now[:3] <= days[1]:
            return False
        if self.skip_interval > 1:
            since_start = datetime.date(*now[:3]) - datetime.date(*days[0])
            return since_start.days % self.skip_interval == 0
        return True

    def get_valid_times(self, t):
        """The (first second, last second) couples valid in the day of ``t``, in order"""
        if not self.is_time_day_valid(t):
            return []
        res = []
        for first, last, sec_from_morning in get_day_parts(t):
            # From the seconds on the clock to the timestamps
            offset = first - sec_from_morning
            for tr in self.timeranges:
                start = max(first, offset + tr.get_sec_from_morning())
                end = min(last, offset + tr.get_end_sec_from_morning())
                if start <= end:
                    res.append((start, end))
        return sorted(res)

    def get_next_valid_day(self, t):
        """First timestamp >= ``t`` in a day of the range, whatever the hours are. None if the
        range is over."""
        (start_time, end_time) = self.get_start_and_end_time(t)
        if start_time is None or t > end_time:
            return None
        return max(start_time, t)

    def get_next_valid_time_from_t(self, t):
        """Return the first timestamp >= ``t`` inside this daterange.

        :param int t: reference timestamp
        :return: the next valid timestamp, or ``None`` when the daterange
            has no valid time left after ``t`` (e.g. a fixed calendar date
            in the past)
        """
        t = int(t)
        if self.is_time_valid(t):
            return t

        for _ in range(MAX_SEARCH_DAYS):
            t = self.get_next_valid_day(t)
            if t is None:
                return None
            for start, end in self.get_valid_times(t):
                if t <= end:
                    return max(t, start)
            # This day is finished, look at the next one
            t = get_next_day(t)
        return None

    def get_next_invalid_time_from_t(self, t):
        """Return the first timestamp >= ``t`` outside this daterange.

        :param int t: reference timestamp
        :return: the next invalid timestamp. If there is none, a timestamp
            more than one year after ``t``.
        """
        t = int(t)
        for _ in range(MAX_SEARCH_DAYS):
            if not self.is_time_valid(t):
                return t
            if self.is_full_day() and self.skip_interval <= 1:
                # Nothing invalid before the end of the last day
                t = self.get_start_and_end_time(t)[1] + 1
            else:
                for start, end in self.get_valid_times(t):
                    if start <= t <= end:
                        t = end + 1
        return t

    def is_full_day(self):
        return any(tr.get_sec_from_morning() == 0 and tr.get_end_sec_from_morning() == 86400
                   for tr in self.timeranges)


""" TODO: Add some comment about this class for the doc"""
class CalendarDaterange(Daterange):
    def is_correct(self):
        b = Daterange.is_correct(self)
        for year, month, day in ((self.syear, self.smon, self.smday),
                                 (self.eyear, self.emon, self.emday)):
            if not (1 <= int(month) <= 12 and 1 <= day <= 31):
                logger.error("Error: %s-%s-%02d is not a valid date", year, month, day)
                b = False
        return b

    def get_days(self, now):
        smon, emon = int(self.smon), int(self.emon)
        # Like for the other ranges, June 31st is the last day of June
        smday = find_day_by_offset(self.syear, Daterange.get_month_by_id(smon), self.smday)
        emday = find_day_by_offset(self.eyear, Daterange.get_month_by_id(emon), self.emday)
        return ((self.syear, smon, smday), (self.eyear, emon, emday))



""" TODO: Add some comment about this class for the doc"""
class StandardDaterange(Daterange):
    def __init__(self, day, other):
        self.other = other
        self.timeranges = []

        for timeinterval in other.split(','):
            self.timeranges.append(Timerange(timeinterval.strip()))
        self.day = day

    # It's correct only if the weekday (Sunday, etc) is a valid one
    def is_correct(self):
        b = self.day in Daterange.weekdays
        if not b:
            logger.error("Error: %s is not a valid day", self.day)
        # Check also if Daterange is correct.
        b &= Daterange.is_correct(self)
        return b

    def get_days(self, now):
        # The day can be after the end of the month, like January 33rd: mktime() accepts it
        days_to_wait = (Daterange.get_weekday_id(self.day) - now.tm_wday) % 7
        day = (now.tm_year, now.tm_mon, now.tm_mday + days_to_wait)
        return (day, day)


class RecurringDaterange(Daterange):
    """A range of days without year: it comes back every year or every month.

    The object lives for months in the daemons, and is asked about any time: what is computed
    for a time must never be kept in the object.
    """

    # The days are counted from 1, or from -1 for the last one
    def is_correct(self):
        b = Daterange.is_correct(self)
        for day in (self.swday_offset if self.swday else self.smday,
                    self.ewday_offset if self.ewday else self.emday):
            if day == 0:
                logger.error("Error: 0 is not a valid day")
                b = False
        return b

    def get_months(self, year, month):
        """The (start month, end month, next end month) of the occurrences to look at, in order,
        from the one before this month. The months are (year, month) couples, and the next end
        month is for the ranges like "december 24 - january 2" or "day 25 - 5"."""
        raise NotImplementedError()

    def get_start_day(self, year, month):
        """Day of this month as (year, month, day), None if there is none (a fifth Monday)"""
        month_name = Daterange.get_month_by_id(month)
        if self.swday:
            day = find_day_by_weekday_offset(year, month_name, self.swday, self.swday_offset)
        else:
            day = find_day_by_offset(year, month_name, self.smday)
        return (year, month, day) if day else None

    def get_end_day(self, year, month):
        month_name = Daterange.get_month_by_id(month)
        if self.ewday:
            day = find_day_by_weekday_offset(year, month_name, self.ewday, self.ewday_offset)
            # "monday 3 - monday 5" goes up to the end of the month if there is no fifth Monday
            if not day and self.ewday_offset > 0:
                day = find_day_by_offset(year, month_name, -1)
        else:
            day = find_day_by_offset(year, month_name, self.emday)
        return (year, month, day) if day else None

    def get_days(self, now):
        for start_month, end_month, next_end_month in self.get_months(now.tm_year, now.tm_mon):
            start = self.get_start_day(*start_month)
            end = self.get_end_day(*end_month)
            if start and end and end < start:
                end = self.get_end_day(*next_end_month)
            if start and end and end >= now[:3]:
                return (start, end)
        return None


class YearlyDaterange(RecurringDaterange):
    def get_months(self, year, month):
        smon = Daterange.get_month_id(self.smon)
        emon = Daterange.get_month_id(self.emon)
        for y in (year - 1, year, year + 1):
            yield ((y, smon), (y, emon), (y + 1, emon))


class MonthlyDaterange(RecurringDaterange):
    def get_months(self, year, month):
        # One year after this month, it is far enough for a fifth weekday
        months = [(year + (month + n) // 12, (month + n) % 12 + 1) for n in range(-2, 12)]
        for this_month, next_month in zip(months, months[1:]):
            yield (this_month, this_month, next_month)


class MonthWeekDayDaterange(YearlyDaterange):
    """monday 1 september, tuesday 1 april - friday 2 may"""

    # It's correct only if the weekdays (Sunday, etc) and the months are valid ones
    def is_correct(self):
        b = YearlyDaterange.is_correct(self)
        for day in (self.swday, self.ewday):
            if day not in Daterange.weekdays:
                logger.error("Error: %s is not a valid day", day)
                b = False
        for month in (self.smon, self.emon):
            if month not in Daterange.months:
                logger.error("Error: %s is not a valid month", month)
                b = False
        return b


class MonthDateDaterange(YearlyDaterange):
    """july 14, december 24 - january 2"""


class WeekDayDaterange(MonthlyDaterange):
    """monday 3, thursday -1, monday 4 - thursday 1"""


class MonthDayDaterange(MonthlyDaterange):
    """day 1, day -1, day 25 - 5"""
