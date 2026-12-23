#!/usr/bin/python

# -*- coding: utf-8 -*-

# Copyright (C) 2009-2014:
#    Sebastien Coavoux, s.coavoux@free.fr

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
from collections import namedtuple

from shinken.log import logger

ModAttr = namedtuple('ModAttr', ['modattr', 'attribute', 'value'])

DICT_MODATTR = {
    "MODATTR_NONE": ModAttr("MODATTR_NONE", "", 0),
    "MODATTR_NOTIFICATIONS_ENABLED":
        ModAttr("MODATTR_NOTIFICATIONS_ENABLED", "notifications_enabled", 1),
    "notifications_enabled": ModAttr("MODATTR_NOTIFICATIONS_ENABLED", "notifications_enabled", 1),
    "MODATTR_ACTIVE_CHECKS_ENABLED":
        ModAttr("MODATTR_ACTIVE_CHECKS_ENABLED", "active_checks_enabled", 2),
    "active_checks_enabled": ModAttr("MODATTR_ACTIVE_CHECKS_ENABLED", "active_checks_enabled", 2),
    "MODATTR_PASSIVE_CHECKS_ENABLED":
        ModAttr("MODATTR_PASSIVE_CHECKS_ENABLED", "passive_checks_enabled", 4),
    "passive_checks_enabled":
        ModAttr("MODATTR_PASSIVE_CHECKS_ENABLED", "passive_checks_enabled", 4),
    "MODATTR_EVENT_HANDLER_ENABLED":
        ModAttr("MODATTR_EVENT_HANDLER_ENABLED", "event_handler_enabled", 8),
    "event_handler_enabled": ModAttr("MODATTR_EVENT_HANDLER_ENABLED", "event_handler_enabled", 8),
    "MODATTR_FLAP_DETECTION_ENABLED":
        ModAttr("MODATTR_FLAP_DETECTION_ENABLED", "flap_detection_enabled", 16),
    "flap_detection_enabled":
        ModAttr("MODATTR_FLAP_DETECTION_ENABLED", "flap_detection_enabled", 16),
    "MODATTR_FAILURE_PREDICTION_ENABLED":
        ModAttr("MODATTR_FAILURE_PREDICTION_ENABLED", "failure_prediction_enabled", 32),
    "failure_prediction_enabled":
        ModAttr("MODATTR_FAILURE_PREDICTION_ENABLED", "failure_prediction_enabled", 32),
    "MODATTR_PERFORMANCE_DATA_ENABLED":
        ModAttr("MODATTR_PERFORMANCE_DATA_ENABLED", "process_perf_data", 64),
    "process_performance_data":
        ModAttr("MODATTR_PERFORMANCE_DATA_ENABLED", "process_performance_data", 64),
    "process_perf_data":
        ModAttr("MODATTR_PERFORMANCE_DATA_ENABLED", "process_perf_data", 64),
    "MODATTR_OBSESSIVE_HANDLER_ENABLED":
        ModAttr("MODATTR_OBSESSIVE_HANDLER_ENABLED", "obsess_over_service", 128),
    "obsess_over_service":
        ModAttr("MODATTR_OBSESSIVE_HANDLER_ENABLED", "obsess_over_service", 128),
    "obsess_over_host":
        ModAttr("MODATTR_OBSESSIVE_HANDLER_ENABLED", "obsess_over_host", 128),
    "MODATTR_EVENT_HANDLER_COMMAND": ModAttr("MODATTR_EVENT_HANDLER_COMMAND", "event_handler", 256),
    "event_handler": ModAttr("MODATTR_EVENT_HANDLER_COMMAND", "event_handler", 256),
    "MODATTR_CHECK_COMMAND": ModAttr("MODATTR_CHECK_COMMAND", "check_command", 512),
    "check_command": ModAttr("MODATTR_CHECK_COMMAND", "check_command", 512),
    "MODATTR_NORMAL_CHECK_INTERVAL":
        ModAttr("MODATTR_NORMAL_CHECK_INTERVAL", "check_interval", 1024),
    "check_interval": ModAttr("MODATTR_NORMAL_CHECK_INTERVAL", "check_interval", 1024),
    "MODATTR_RETRY_CHECK_INTERVAL": ModAttr("MODATTR_RETRY_CHECK_INTERVAL", "retry_interval", 2048),
    "retry_interval": ModAttr("MODATTR_RETRY_CHECK_INTERVAL", "retry_interval", 2048),
    "MODATTR_MAX_CHECK_ATTEMPTS": ModAttr("MODATTR_MAX_CHECK_ATTEMPTS", "max_check_attempts", 4096),
    "max_check_attempts": ModAttr("MODATTR_MAX_CHECK_ATTEMPTS", "max_check_attempts", 4096),
    "MODATTR_FRESHNESS_CHECKS_ENABLED":
        ModAttr("MODATTR_FRESHNESS_CHECKS_ENABLED", "check_freshness", 8192),
    "check_freshness": ModAttr("MODATTR_FRESHNESS_CHECKS_ENABLED", "check_freshness", 8192),
    "MODATTR_CHECK_TIMEPERIOD": ModAttr("MODATTR_CHECK_TIMEPERIOD", "check_period", 16384),
    "check_period": ModAttr("MODATTR_CHECK_TIMEPERIOD", "check_period", 16384),
    "MODATTR_CUSTOM_VARIABLE": ModAttr("MODATTR_CUSTOM_VARIABLE", "customs", 32768),
    "custom_variable": ModAttr("MODATTR_CUSTOM_VARIABLE", "customs", 32768),
    "MODATTR_NOTIFICATION_TIMEPERIOD":
        ModAttr("MODATTR_NOTIFICATION_TIMEPERIOD", "notification_period", 65536),
    "notification_period": ModAttr("MODATTR_NOTIFICATION_TIMEPERIOD", "notification_period", 65536),

}

try:
    from setproctitle import setproctitle
except ImportError as err:
    setproctitle = lambda s: None


class RateLimiter(object):
    """Tell whether a repeated message can be logged again.

    Requests come many times per second: the same problem is worth one line per
    period.
    """

    MIN_LIMIT = 100

    def __init__(self, period=60):
        self.period = period
        self.last_times = {}
        # How many times each subject was refused since it was allowed
        self.refusals = {}
        # Above this number of subjects, forget the old ones
        self.limit = self.MIN_LIMIT

    def allows(self, subject):
        now = time.monotonic()
        if now - self.last_times.get(subject, -self.period) < self.period:
            self.refusals[subject] = self.refusals.get(subject, 0) + 1
            return False
        self.last_times[subject] = now
        if len(self.last_times) > self.limit:
            self.forget_old_subjects(now)
        return True

    def pop_refusals(self, subject):
        """Return how many messages were not logged, to call when this one is allowed."""
        return self.refusals.pop(subject, 0)

    def forget_old_subjects(self, now):
        """The table does not grow for ever. Not called for each new subject: it is long."""
        # copy() is atomic: another thread can be adding a subject. No lock, a process that is
        # forked at the wrong time would wait for ever.
        self.last_times = {subject: last for subject, last in self.last_times.copy().items()
                           if now - last < self.period}
        self.refusals = {subject: count for subject, count in self.refusals.copy().items()
                         if subject in self.last_times}
        self.limit = max(self.MIN_LIMIT, 2 * len(self.last_times))


# One warning per hour and per queue
_full_queues = RateLimiter(period=3600)


def limit_queue(queue, maximum, description):
    """Drop the oldest elements of a list that waits for a daemon, if it is too long.

    :param str description: what is in the queue and for whom, for the warning
    """
    if len(queue) <= maximum:
        return
    del queue[:-maximum]
    if _full_queues.allows(description):
        logger.warning('More than %d %s are waiting: the oldest ones are dropped',
                       maximum, description)
