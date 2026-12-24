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

"""Nagios compatible external commands.

External commands are text lines such as::

    [1700000000] SCHEDULE_HOST_DOWNTIME;srv-web;1700000000;1700003600;1;0;3600;admin;upgrade

They reach Shinken through the ``nagios.cmd`` named pipe (``named_pipe``
module of the arbiter or receiver), Livestatus ``COMMAND`` requests, the
HTTP API of the receivers, or are pushed by modules.

:class:`ExternalCommand` is the line in transit between daemons, and
:class:`ExternalCommandManager` parses the lines and applies them. The
manager works in one of three modes:

* ``dispatcher`` (arbiter): finds the scheduler that manages the host and
  forwards the command to it (global commands go to every scheduler);
* ``receiver`` (receiver): forwards host related commands to the scheduler
  that manages the host;
* ``applyer`` (scheduler): runs the command on the scheduler objects, one
  method per command (``ACKNOWLEDGE_SVC_PROBLEM``, ``DISABLE_HOST_CHECK``...).
"""

import errno
import os
import stat
import time
import traceback
import re
import sys

PY3 = sys.version_info >= (3,)
if PY3:
    long = int

from shinken.util import to_int, to_bool, split_semicolon, bytes_to_unicode, format_date
from shinken.downtime import Downtime
from shinken.contactdowntime import ContactDowntime
from shinken.comment import Comment
from shinken.commandcall import CommandCall
from shinken.log import logger, naglog_result
from shinken.macroresolver import MacroResolver
from shinken.objects.pollerlink import PollerLink
from shinken.eventhandler import EventHandler
from shinken.notification import Notification
from shinken.brok import Brok
from shinken.misc.common import DICT_MODATTR, RateLimiter

# Limits of the integers accepted in a command. A date after the year 9999 breaks the time
# functions, later and far from here, in the main loop of the scheduler. The ids of the
# comments and downtimes are dates in microseconds, and to_int() is exact up to 2^53.
MAX_INT = 253402300799
MAX_ID = 2 ** 53


def to_limited_int(val, limit):
    """Convert ``val`` like to_int(), and raise a ValueError if it is above ``limit``."""
    number = to_int(val)
    if abs(number) > limit:
        raise ValueError("%s is out of range" % val)
    return number


class ExternalCommand:
    """A raw external command line, as received from a command source.

    Instances are pickled between daemons (receiver/arbiter -> scheduler),
    so they only carry the text of the command.

    :ivar str cmd_line: the command, e.g. ``[1700000000] DISABLE_HOST_CHECK;srv-web``
    """
    my_type = 'externalcommand'

    def __init__(self, cmd_line):
        self.cmd_line = cmd_line


class ExternalCommandManager:
    """Parse external commands and dispatch or apply them.

    :cvar dict commands: the known commands. For each command name:
        ``global`` (True if it does not target a host, service, contact...),
        ``args`` (the type of each argument: ``'host'``, ``'service'``,
        ``'to_bool'``, ``'to_int'``, ``'id'`` for the id of a comment or
        downtime, ``None`` for a raw string...) and optionally
        ``internal`` (Shinken specific command) or ``unsupported`` (Nagios
        command that Shinken refuses, with a warning).
    """

    commands = {
        'CHANGE_CONTACT_MODSATTR':
            {'global': True, 'args': ['contact', 'to_int']},
        'CHANGE_CONTACT_MODHATTR':
            {'global': True, 'args': ['contact', 'to_int']},
        'CHANGE_CONTACT_MODATTR':
            {'global': True, 'args': ['contact', 'to_int']},
        'CHANGE_CONTACT_HOST_NOTIFICATION_TIMEPERIOD':
            {'global': True, 'args': ['contact', 'time_period']},
        'ADD_SVC_COMMENT':
            {'global': False, 'args': ['service', 'to_bool', 'author', None]},
        'ADD_HOST_COMMENT':
            {'global': False, 'args': ['host', 'to_bool', 'author', None]},
        'ACKNOWLEDGE_SVC_PROBLEM':
            {'global': False, 'args': ['service', 'to_int', 'to_bool', 'to_bool', 'author', None]},
        'ACKNOWLEDGE_HOST_PROBLEM':
            {'global': False, 'args': ['host', 'to_int', 'to_bool', 'to_bool', 'author', None]},
        'ACKNOWLEDGE_SVC_PROBLEM_EXPIRE':
            {'global': False, 'args': ['service', 'to_int', 'to_bool',
                                       'to_bool', 'to_int', 'author', None]},
        'ACKNOWLEDGE_HOST_PROBLEM_EXPIRE':
            {'global': False,
             'args': ['host', 'to_int', 'to_bool', 'to_bool', 'to_int', 'author', None]},
        'CHANGE_CONTACT_SVC_NOTIFICATION_TIMEPERIOD':
            {'global': True, 'args': ['contact', 'time_period']},
        'CHANGE_CUSTOM_CONTACT_VAR':
            {'global': True, 'args': ['contact', None, None]},
        'CHANGE_CUSTOM_HOST_VAR':
            {'global': False, 'args': ['host', None, None]},
        'CHANGE_CUSTOM_SVC_VAR':
            {'global': False, 'args': ['service', None, None]},
        'CHANGE_GLOBAL_HOST_EVENT_HANDLER':
            {'global': True, 'args': ['command']},
        'CHANGE_GLOBAL_SVC_EVENT_HANDLER':
            {'global': True, 'args': ['command']},
        'CHANGE_HOST_CHECK_COMMAND':
            {'global': False, 'args': ['host', 'command']},
        'CHANGE_HOST_CHECK_TIMEPERIOD':
            {'global': False, 'args': ['host', 'time_period']},
        'CHANGE_HOST_EVENT_HANDLER':
            {'global': False, 'args': ['host', 'command']},
        'CHANGE_HOST_MODATTR':
            {'global': False, 'args': ['host', 'to_int']},
        'CHANGE_HOST_NOTIFICATION_TIMEPERIOD':
            {'global': False, 'args': ['host', 'time_period']},
        'CHANGE_MAX_HOST_CHECK_ATTEMPTS':
            {'global': False, 'args': ['host', 'to_int']},
        'CHANGE_MAX_SVC_CHECK_ATTEMPTS':
            {'global': False, 'args': ['service', 'to_int']},
        'CHANGE_NORMAL_HOST_CHECK_INTERVAL':
            {'global': False, 'args': ['host', 'to_int']},
        'CHANGE_NORMAL_SVC_CHECK_INTERVAL':
            {'global': False, 'args': ['service', 'to_int']},
        'CHANGE_RETRY_HOST_CHECK_INTERVAL':
            {'global': False, 'args': ['host', 'to_int']},
        'CHANGE_RETRY_SVC_CHECK_INTERVAL':
            {'global': False, 'args': ['service', 'to_int']},
        'CHANGE_SVC_CHECK_COMMAND':
            {'global': False, 'args': ['service', 'command']},
        'CHANGE_SVC_CHECK_TIMEPERIOD':
            {'global': False, 'args': ['service', 'time_period']},
        'CHANGE_SVC_EVENT_HANDLER':
            {'global': False, 'args': ['service', 'command']},
        'CHANGE_SVC_MODATTR':
            {'global': False, 'args': ['service', 'to_int']},
        'CHANGE_SVC_NOTIFICATION_TIMEPERIOD':
            {'global': False, 'args': ['service', 'time_period']},
        'DELAY_HOST_NOTIFICATION':
            {'global': False, 'args': ['host', 'to_int']},
        'DELAY_SVC_NOTIFICATION':
            {'global': False, 'args': ['service', 'to_int']},
        'DEL_ALL_HOST_COMMENTS':
            {'global': False, 'args': ['host']},
        'DEL_ALL_HOST_DOWNTIMES':
            {'global': False, 'args': ['host']},
        'DEL_ALL_SVC_COMMENTS':
            {'global': False, 'args': ['service']},
        'DEL_ALL_SVC_DOWNTIMES':
            {'global': False, 'args': ['service']},
        'DEL_CONTACT_DOWNTIME':
            {'global': True, 'args': ['id']},
        'DEL_HOST_COMMENT':
            {'global': True, 'args': ['id']},
        'DEL_HOST_DOWNTIME':
            {'global': True, 'args': ['id']},
        'DEL_SVC_COMMENT':
            {'global': True, 'args': ['id']},
        'DEL_SVC_DOWNTIME':
            {'global': True, 'args': ['id']},
        'DISABLE_ALL_NOTIFICATIONS_BEYOND_HOST':
            {'global': False, 'args': ['host']},
        'DISABLE_CONTACTGROUP_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['contact_group']},
        'DISABLE_CONTACTGROUP_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['contact_group']},
        'DISABLE_CONTACT_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['contact']},
        'DISABLE_CONTACT_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['contact']},
        'DISABLE_EVENT_HANDLERS':
            {'global': True, 'args': []},
        'DISABLE_FAILURE_PREDICTION':
            {'global': True, 'args': [], 'unsupported': True},
        'DISABLE_FLAP_DETECTION':
            {'global': True, 'args': []},
        'DISABLE_HOSTGROUP_HOST_CHECKS':
            {'global': True, 'args': ['host_group']},
        'DISABLE_HOSTGROUP_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['host_group']},
        'DISABLE_HOSTGROUP_PASSIVE_HOST_CHECKS':
            {'global': True, 'args': ['host_group']},
        'DISABLE_HOSTGROUP_PASSIVE_SVC_CHECKS':
            {'global': True, 'args': ['host_group']},
        'DISABLE_HOSTGROUP_SVC_CHECKS':
            {'global': True, 'args': ['host_group']},
        'DISABLE_HOSTGROUP_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['host_group']},
        'DISABLE_HOST_AND_CHILD_NOTIFICATIONS':
            {'global': False, 'args': ['host']},
        'DISABLE_HOST_CHECK':
            {'global': False, 'args': ['host']},
        'DISABLE_HOST_EVENT_HANDLER':
            {'global': False, 'args': ['host']},
        'DISABLE_HOST_FLAP_DETECTION':
            {'global': False, 'args': ['host']},
        'DISABLE_HOST_FRESHNESS_CHECKS':
            {'global': True, 'args': []},
        'DISABLE_HOST_NOTIFICATIONS':
            {'global': False, 'args': ['host']},
        'DISABLE_HOST_SVC_CHECKS':
            {'global': False, 'args': ['host']},
        'DISABLE_HOST_SVC_NOTIFICATIONS':
            {'global': False, 'args': ['host']},
        'DISABLE_NOTIFICATIONS':
            {'global': True, 'args': []},
        'DISABLE_PASSIVE_HOST_CHECKS':
            {'global': False, 'args': ['host']},
        'DISABLE_PASSIVE_SVC_CHECKS':
            {'global': False, 'args': ['service']},
        'DISABLE_PERFORMANCE_DATA':
            {'global': True, 'args': []},
        'DISABLE_SERVICEGROUP_HOST_CHECKS':
            {'global': True, 'args': ['service_group']},
        'DISABLE_SERVICEGROUP_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['service_group']},
        'DISABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS':
            {'global': True, 'args': ['service_group']},
        'DISABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS':
            {'global': True, 'args': ['service_group']},
        'DISABLE_SERVICEGROUP_SVC_CHECKS':
            {'global': True, 'args': ['service_group']},
        'DISABLE_SERVICEGROUP_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['service_group']},
        'DISABLE_SERVICE_FLAP_DETECTION':
            {'global': False, 'args': ['service']},
        'DISABLE_SERVICE_FRESHNESS_CHECKS':
            {'global': True, 'args': []},
        'DISABLE_SVC_CHECK':
            {'global': False, 'args': ['service']},
        'DISABLE_SVC_EVENT_HANDLER':
            {'global': False, 'args': ['service']},
        'DISABLE_SVC_FLAP_DETECTION':
            {'global': False, 'args': ['service']},
        'DISABLE_SVC_NOTIFICATIONS':
            {'global': False, 'args': ['service']},
        'ENABLE_ALL_NOTIFICATIONS_BEYOND_HOST':
            {'global': False, 'args': ['host']},
        'ENABLE_CONTACTGROUP_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['contact_group']},
        'ENABLE_CONTACTGROUP_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['contact_group']},
        'ENABLE_CONTACT_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['contact']},
        'ENABLE_CONTACT_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['contact']},
        'ENABLE_EVENT_HANDLERS':
            {'global': True, 'args': []},
        'ENABLE_FAILURE_PREDICTION':
            {'global': True, 'args': [], 'unsupported': True},
        'ENABLE_FLAP_DETECTION':
            {'global': True, 'args': []},
        'ENABLE_HOSTGROUP_HOST_CHECKS':
            {'global': True, 'args': ['host_group']},
        'ENABLE_HOSTGROUP_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['host_group']},
        'ENABLE_HOSTGROUP_PASSIVE_HOST_CHECKS':
            {'global': True, 'args': ['host_group']},
        'ENABLE_HOSTGROUP_PASSIVE_SVC_CHECKS':
            {'global': True, 'args': ['host_group']},
        'ENABLE_HOSTGROUP_SVC_CHECKS':
            {'global': True, 'args': ['host_group']},
        'ENABLE_HOSTGROUP_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['host_group']},
        'ENABLE_HOST_AND_CHILD_NOTIFICATIONS':
            {'global': False, 'args': ['host']},
        'ENABLE_HOST_CHECK':
            {'global': False, 'args': ['host']},
        'ENABLE_HOST_EVENT_HANDLER':
            {'global': False, 'args': ['host']},
        'ENABLE_HOST_FLAP_DETECTION':
            {'global': False, 'args': ['host']},
        'ENABLE_HOST_FRESHNESS_CHECKS':
            {'global': True, 'args': []},
        'ENABLE_HOST_NOTIFICATIONS':
            {'global': False, 'args': ['host']},
        'ENABLE_HOST_SVC_CHECKS':
            {'global': False, 'args': ['host']},
        'ENABLE_HOST_SVC_NOTIFICATIONS':
            {'global': False, 'args': ['host']},
        'ENABLE_NOTIFICATIONS':
            {'global': True, 'args': []},
        'ENABLE_PASSIVE_HOST_CHECKS':
            {'global': False, 'args': ['host']},
        'ENABLE_PASSIVE_SVC_CHECKS':
            {'global': False, 'args': ['service']},
        'ENABLE_PERFORMANCE_DATA':
            {'global': True, 'args': []},
        'ENABLE_SERVICEGROUP_HOST_CHECKS':
            {'global': True, 'args': ['service_group']},
        'ENABLE_SERVICEGROUP_HOST_NOTIFICATIONS':
            {'global': True, 'args': ['service_group']},
        'ENABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS':
            {'global': True, 'args': ['service_group']},
        'ENABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS':
            {'global': True, 'args': ['service_group']},
        'ENABLE_SERVICEGROUP_SVC_CHECKS':
            {'global': True, 'args': ['service_group']},
        'ENABLE_SERVICEGROUP_SVC_NOTIFICATIONS':
            {'global': True, 'args': ['service_group']},
        'ENABLE_SERVICE_FRESHNESS_CHECKS':
            {'global': True, 'args': []},
        'ENABLE_SVC_CHECK':
            {'global': False, 'args': ['service']},
        'ENABLE_SVC_EVENT_HANDLER':
            {'global': False, 'args': ['service']},
        'ENABLE_SVC_FLAP_DETECTION':
            {'global': False, 'args': ['service']},
        'ENABLE_SVC_NOTIFICATIONS':
            {'global': False, 'args': ['service']},
        'PROCESS_FILE':
            {'global': True, 'args': [None, 'to_bool'], 'unsupported': True},
        'PROCESS_HOST_CHECK_RESULT':
            {'global': False, 'args': ['host', 'to_int', None]},
        'PROCESS_HOST_OUTPUT':
            {'global': False, 'args': ['host', None]},
        'PROCESS_SERVICE_CHECK_RESULT':
            {'global': False, 'args': ['service', 'to_int', None]},
        'PROCESS_SERVICE_OUTPUT':
            {'global': False, 'args': ['service', None]},
        'READ_STATE_INFORMATION':
            {'global': True, 'args': [], 'unsupported': True},
        'REMOVE_HOST_ACKNOWLEDGEMENT':
            {'global': False, 'args': ['host']},
        'REMOVE_SVC_ACKNOWLEDGEMENT':
            {'global': False, 'args': ['service']},
        'RESTART_PROGRAM':
            {'global': True, 'internal': True, 'args': []},
        # Thruk's own "Restart the Monitoring process" button
        # (cmd_typ=13, share/thruk/templates/cmd/cmd_typ_13.tt) sends the
        # literal command name "RESTART_PROCESS", not "RESTART_PROGRAM" --
        # alias it so that button actually does something.
        'RESTART_PROCESS':
            {'global': True, 'internal': True, 'args': []},
        'RELOAD_CONFIG':
            {'global': True, 'internal': True, 'args': []},
        'SAVE_STATE_INFORMATION':
            {'global': True, 'args': []},
        'SCHEDULE_AND_PROPAGATE_HOST_DOWNTIME':
            {'global': False, 'args': ['host', 'to_int', 'to_int', 'to_bool',
                                       'id', 'to_int', 'author', None]},
        'SCHEDULE_AND_PROPAGATE_TRIGGERED_HOST_DOWNTIME':
            {'global': False, 'args': ['host', 'to_int', 'to_int', 'to_bool',
                                       'id', 'to_int', 'author', None]},
        'SCHEDULE_CONTACT_DOWNTIME':
            {'global': True, 'args': ['contact', 'to_int', 'to_int', 'author', None]},
        'SCHEDULE_FORCED_HOST_CHECK':
            {'global': False, 'args': ['host', 'to_int']},
        'SCHEDULE_FORCED_HOST_SVC_CHECKS':
            {'global': False, 'args': ['host', 'to_int']},
        'SCHEDULE_FORCED_SVC_CHECK':
            {'global': False, 'args': ['service', 'to_int']},
        'SCHEDULE_HOSTGROUP_HOST_DOWNTIME':
            {'global': True, 'args': ['host_group', 'to_int', 'to_int',
                                      'to_bool', 'id', 'to_int', 'author', None]},
        'SCHEDULE_HOSTGROUP_SVC_DOWNTIME':
            {'global': True, 'args': ['host_group', 'to_int', 'to_int', 'to_bool',
                                      'id', 'to_int', 'author', None]},
        'SCHEDULE_HOST_CHECK':
            {'global': False, 'args': ['host', 'to_int']},
        'SCHEDULE_HOST_DOWNTIME':
            {'global': False, 'args': ['host', 'to_int', 'to_int', 'to_bool',
                                       'id', 'to_int', 'author', None]},
        'SCHEDULE_HOST_SVC_CHECKS':
            {'global': False, 'args': ['host', 'to_int']},
        'SCHEDULE_HOST_SVC_DOWNTIME':
            {'global': False, 'args': ['host', 'to_int', 'to_int', 'to_bool',
                                       'id', 'to_int', 'author', None]},
        'SCHEDULE_SERVICEGROUP_HOST_DOWNTIME':
            {'global': True, 'args': ['service_group', 'to_int', 'to_int', 'to_bool',
                                      'id', 'to_int', 'author', None]},
        'SCHEDULE_SERVICEGROUP_SVC_DOWNTIME':
            {'global': True, 'args': ['service_group', 'to_int', 'to_int', 'to_bool',
                                      'id', 'to_int', 'author', None]},
        'SCHEDULE_SVC_CHECK':
            {'global': False, 'args': ['service', 'to_int']},
        'SCHEDULE_SVC_DOWNTIME': {'global': False, 'args': ['service', 'to_int', 'to_int',
                                                            'to_bool', 'id', 'to_int',
                                                            'author', None]},
        'SEND_CUSTOM_HOST_NOTIFICATION':
            {'global': False, 'args': ['host', 'to_int', 'author', None]},
        'SEND_CUSTOM_SVC_NOTIFICATION':
            {'global': False, 'args': ['service', 'to_int', 'author', None]},
        'SET_HOST_NOTIFICATION_NUMBER':
            {'global': False, 'args': ['host', 'to_int']},
        'SET_SVC_NOTIFICATION_NUMBER':
            {'global': False, 'args': ['service', 'to_int']},
        'SHUTDOWN_PROGRAM':
            {'global': True, 'args': [], 'unsupported': True},
        'START_ACCEPTING_PASSIVE_HOST_CHECKS':
            {'global': True, 'args': []},
        'START_ACCEPTING_PASSIVE_SVC_CHECKS':
            {'global': True, 'args': []},
        'START_EXECUTING_HOST_CHECKS':
            {'global': True, 'args': []},
        'START_EXECUTING_SVC_CHECKS':
            {'global': True, 'args': []},
        'START_OBSESSING_OVER_HOST':
            {'global': False, 'args': ['host']},
        'START_OBSESSING_OVER_HOST_CHECKS':
            {'global': True, 'args': []},
        'START_OBSESSING_OVER_SVC':
            {'global': False, 'args': ['service']},
        'START_OBSESSING_OVER_SVC_CHECKS':
            {'global': True, 'args': []},
        'STOP_ACCEPTING_PASSIVE_HOST_CHECKS':
            {'global': True, 'args': []},
        'STOP_ACCEPTING_PASSIVE_SVC_CHECKS':
            {'global': True, 'args': []},
        'STOP_EXECUTING_HOST_CHECKS':
            {'global': True, 'args': []},
        'STOP_EXECUTING_SVC_CHECKS':
            {'global': True, 'args': []},
        'STOP_OBSESSING_OVER_HOST':
            {'global': False, 'args': ['host']},
        'STOP_OBSESSING_OVER_HOST_CHECKS':
            {'global': True, 'args': []},
        'STOP_OBSESSING_OVER_SVC':
            {'global': False, 'args': ['service']},
        'STOP_OBSESSING_OVER_SVC_CHECKS':
            {'global': True, 'args': []},
        'LAUNCH_SVC_EVENT_HANDLER':
            {'global': False, 'args': ['service']},
        'LAUNCH_HOST_EVENT_HANDLER':
            {'global': False, 'args': ['host']},
        # Now internal calls
        'ADD_SIMPLE_HOST_DEPENDENCY':
            {'global': False, 'args': ['host', 'host']},
        'DEL_HOST_DEPENDENCY':
            {'global': False, 'args': ['host', 'host']},
        'ADD_SIMPLE_POLLER':
            {'global': True, 'internal': True, 'args': [None, None, None, None]},
    }

    def __init__(self, conf, mode):
        """
        :param conf: the configuration (arbiter) or the scheduler part of it
        :param str mode: ``'dispatcher'``, ``'receiver'`` or ``'applyer'``
        """
        self.mode = mode
        if conf:
            self.conf = conf
            self.hosts = conf.hosts
            self.services = conf.services
            self.contacts = conf.contacts
            self.hostgroups = conf.hostgroups
            self.commands = conf.commands
            self.servicegroups = conf.servicegroups
            self.contactgroups = conf.contactgroups
            self.timeperiods = conf.timeperiods
            self.pipe_path = conf.command_file

        self.fifo = None
        self.cmd_fragments = b''
        if self.mode == 'dispatcher':
            self.confs = conf.confs
        # Will change for each command read, so if a command need it,
        # it can get it
        self.current_timestamp = 0
        # A sender with a wrong clock, or that knows an object that was removed, gives results
        # all the time: one line per hour and object
        self.repeated_warnings = RateLimiter(period=3600)
        self.refusal_logged = False
        # The name and the EventHandler of the running command that reloads or restarts Shinken
        self.admin_command = None

    def load_scheduler(self, scheduler):
        self.sched = scheduler

    def load_arbiter(self, arbiter):
        self.arbiter = arbiter

    def load_receiver(self, receiver):
        self.receiver = receiver


    # Size of a read on the command pipe
    PIPE_READ_SIZE = 8096

    def open(self):
        """Open the external command named pipe (``command_file``) for reading.

        At the first call, any existing file is removed and the FIFO is
        created with the mode 0660. The pipe is opened in non blocking mode
        so that the daemon main loop can poll it with select().

        :return: the file descriptor of the pipe, or None on error (the
            error is logged with the pipe path)
        """
        if self.fifo is None:
            try:
                if os.path.lexists(self.pipe_path):
                    os.unlink(self.pipe_path)
                os.mkfifo(self.pipe_path, 0o660)
                # mkfifo() honours the umask: force the expected mode
                os.chmod(self.pipe_path, 0o660)
            except OSError as exp:
                logger.error("Pipe creation failed (%s): %s", self.pipe_path, exp)
                return None
        try:
            if not stat.S_ISFIFO(os.stat(self.pipe_path).st_mode):
                logger.error("The command file %s is not a named pipe", self.pipe_path)
                return None
            self.fifo = os.open(self.pipe_path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as exp:
            logger.error("Cannot open the command pipe %s: %s", self.pipe_path, exp)
            return None
        return self.fifo

    def get(self):
        """Read the available external commands from the named pipe.

        The pipe carries bytes: complete lines are decoded as UTF-8
        (invalid sequences are replaced, never fatal) and turned into
        :class:`ExternalCommand` objects. A command split by a full read is
        kept and completed by the next read.

        When the writer closed the pipe (end of file), the descriptor is
        closed and an empty list is returned: the caller then re-opens the
        pipe with :meth:`open`.

        :return: the list of :class:`ExternalCommand` read
        """
        try:
            buf = os.read(self.fifo, self.PIPE_READ_SIZE)
        except OSError as exp:
            if exp.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                # No data available right now
                return []
            raise
        fullbuf = len(buf) == self.PIPE_READ_SIZE
        # If the buffer ended with a fragment last time, prepend it here
        buf = self.cmd_fragments + buf
        self.cmd_fragments = b''
        if not buf:
            # End of file: every writer closed the pipe. "Reset" the fifo
            # here, it will be re-opened in the main loop.
            os.close(self.fifo)
            return []
        lines = buf.split(b'\n')
        if fullbuf and not buf.endswith(b'\n'):
            # The buffer was full but ends with a command fragment
            self.cmd_fragments = lines.pop()
        return [ExternalCommand(line.decode('utf-8', 'replace').rstrip('\r'))
                for line in lines if line.strip()]


    def resolve_command(self, excmd):
        """Parse an external command and apply or dispatch it.

        In ``dispatcher`` mode the command is logged (if
        ``log_external_commands``) and forwarded to the scheduler(s); in
        ``applyer`` mode the method named after the command is called with
        the resolved arguments. Invalid commands are ignored (logged as a
        warning).

        A command comes from outside and is resolved with many others, in
        the main loop of the daemon: whatever happens with this one, it is
        logged and never raised to the caller.

        :param ExternalCommand excmd: the command to resolve
        """
        try:
            self._resolve_command(excmd)
        except Exception:
            logger.error("The external command '%s' failed, it is ignored: %s",
                         getattr(excmd, 'cmd_line', excmd), traceback.format_exc())


    def _resolve_command(self, excmd):
        # Maybe the command is invalid. Bailout
        try:
            command = excmd.cmd_line
        except AttributeError as exp:
            logger.debug("resolve_command:: error with command %s: %s", excmd, exp)
            return

        # The commands of the pipes and of Livestatus all go through an arbiter or a scheduler.
        # A receiver does not have this option: the daemon that it sends them to refuses them
        if self.mode != 'receiver' and not self.conf.check_external_commands:
            if not self.refusal_logged:
                self.refusal_logged = True
                logger.warning("The external commands are refused: check_external_commands is 0 "
                               "in the configuration. This message is given once, for the first "
                               "command: %s", command.strip().split(';')[0])
            return

        # Strip and get utf8 only strings
        command = command.strip()

        # Only log if we are in the Arbiter
        if self.mode == 'dispatcher' and self.conf.log_external_commands:
            # Fix #1263
            # logger.info('EXTERNAL COMMAND: ' + command.rstrip())
            naglog_result('info', 'EXTERNAL COMMAND: ' + command.rstrip())
        r = self.get_command_and_args(command, excmd)

        # If we are a receiver, bail out here
        if self.mode == 'receiver':
            return

        if r is not None:
            is_global = r['global']
            if not is_global:
                c_name = r['c_name']
                args = r['args']
                logger.debug("Got commands %s %s", c_name, str(args))
                f = getattr(self, c_name)
                f(* args)
            else:
                command = r['cmd']
                self.dispatch_global_command(command)


    # Ok the command is not for every one, so we search
    # by the hostname which scheduler have the host. Then send
    # the command
    def search_host_and_dispatch(self, host_name, command, extcmd):
        """Forward a host related command to the scheduler managing the host.

        Passive check results for unknown hosts are turned into
        ``unknown_*_check_result`` broks when
        ``accept_passive_unknown_check_results`` is set.

        :param str host_name: the host targeted by the command
        :param str command: the command line
        :param ExternalCommand extcmd: the command object (receiver mode)
        """
        logger.debug("Calling search_host_and_dispatch for %s", host_name)
        host_found = False

        # If we are a receiver, just look in the receiver
        if self.mode == 'receiver':
            sched = self.receiver.get_sched_from_hname(host_name)
            if sched:
                host_found = True
                # Neither at the info level nor with the whole scheduler: it is one line, and
                # one brok, for each passive check result, and sched has the pending commands
                logger.debug("Receiver pushing the external command '%s' to the scheduler %s",
                             command, sched.get('uri'))
                sched['external_commands'].append(extcmd)
        else:
            for cfg in self.confs.values():
                if cfg.hosts.find_by_name(host_name) is not None:
                    logger.debug("Host %s found in a configuration", host_name)
                    host_found = True
                    self.dispatch_to_conf(command, cfg)
                    break
        if not host_found:
            daemon = getattr(self, 'receiver', getattr(self, 'arbiter', None))
            b = None
            if daemon.accept_passive_unknown_check_results and (
                    self.mode != 'receiver' or daemon.is_unknown_host(host_name)):
                b = self.get_unknown_check_result_brok(command)
            # There is a brok only for the passive check results
            if b is not None:
                daemon.add(b)
            elif self.mode == 'receiver':
                # Maybe the arbiter knows it: a host of another realm, or that it did not
                # give us yet
                daemon.external_commands.append(extcmd)
            else:
                self.log_unknown_object(command, 'host', "host '%s'" % host_name)


    def log_unknown_object(self, command, kind, target):
        """Say why a command does nothing. The first time, then once per hour.

        :param str command: the command line
        :param str kind: what does not exist, host or service
        :param str target: its name
        """
        name = command.split(';')[0].split(' ')[-1]
        if not self.repeated_warnings.allows((name, target)):
            return
        others = self.repeated_warnings.pop_refusals((name, target))
        logger.warning("A command was received for %s, but the %s could not be found! "
                       "It was %s%s", target, kind, name,
                       " (and %d others since the last warning)" % others if others else "")


    # Takes a PROCESS_SERVICE_CHECK_RESULT
    #  external command line and returns an unknown_[type]_check_result brok
    @staticmethod
    def get_unknown_check_result_brok(cmd_line):

        match = re.match(
            r'^\[([0-9]{10})] PROCESS_(SERVICE)_CHECK_RESULT;'
            r'([^\;]*);([^\;]*);([^\;]*);([^\|]*)(?:\|(.*))?', cmd_line)
        if not match:
            match = re.match(
                r'^\[([0-9]{10})] PROCESS_(HOST)_CHECK_RESULT;'
                r'([^\;]*);([^\;]*);([^\|]*)(?:\|(.*))?', cmd_line)

        if not match:
            return None

        data = {
            'time_stamp': int(match.group(1)),
            'host_name': match.group(3),
        }

        if match.group(2) == 'SERVICE':
            data['service_description'] = match.group(4)
            data['return_code'] = match.group(5)
            data['output'] = match.group(6)
            data['perf_data'] = match.group(7)
        else:
            data['return_code'] = match.group(4)
            data['output'] = match.group(5)
            data['perf_data'] = match.group(6)

        b = Brok('unknown_%s_check_result' % match.group(2).lower(), data)

        return b

    # Scheduler side of accept_passive_unknown_check_results
    def add_unknown_check_result(self, command):
        """Raise a brok for the passive check result of an unknown host or service.

        :return: False if the option is not set, or if the command is not a
            passive check result
        """
        b = None
        if self.conf.accept_passive_unknown_check_results:
            b = self.get_unknown_check_result_brok(command)
        if b is None:
            return False
        self.sched.add_Brok(b)
        return True


    # The command is global, so sent it to every schedulers
    def dispatch_global_command(self, command):
        """Send a global command (not tied to an object) to every scheduler that has
        a configuration: a spare that waits has nothing to apply it to."""
        for cfg in self.confs.values():
            self.dispatch_to_conf(command, cfg)


    @staticmethod
    def dispatch_to_conf(command, cfg):
        """Queue a command for the scheduler that manages a configuration.

        If there is none for now, because it is dead and not replaced yet, the
        command waits with the configuration.
        """
        if cfg.is_assigned:
            logger.debug("Sending the command to the scheduler %s", cfg.assigned_to.get_name())
            cfg.assigned_to.external_commands.append(command)
        else:
            cfg.external_commands.append(command)


    # We need to get the first part, the command name, and the reference ext command object
    def get_command_and_args(self, command, extcmd=None):
        """Split and check an external command line.

        :param str command: ``[timestamp] COMMAND_NAME;arg1;arg2...``
        :param ExternalCommand extcmd: the original command object
        :return: None if the command is malformed, unknown or targets an
            unknown object. Otherwise a dict: ``{'global': True, 'cmd':
            command}`` for a global command (dispatcher mode), or
            ``{'global': False, 'c_name': name, 'args': resolved_args}``
            with the arguments converted to objects (hosts, services,
            contacts...) and Python types.
        """
        # safe_print("Trying to resolve", command)
        command = command.rstrip()
        elts = split_semicolon(command)  # danger!!! passive checkresults with perfdata
        part1 = elts[0]

        elts2 = part1.split(' ')
        # print "Elts2:", elts2
        if len(elts2) != 2:
            logger.warning("Malformed external command '%s'", command)
            return None
        ts = elts2[0]
        # Now we will get the timestamps as [123456]
        if not ts.startswith('[') or not ts.endswith(']'):
            logger.warning("Malformed external command '%s'", command)
            return None
        # Ok we remove the [ ]
        ts = ts[1:-1]
        try:  # is an int or not?
            self.current_timestamp = to_limited_int(ts, MAX_INT)
        except (ValueError, OverflowError) as exp:
            logger.warning("Malformed external command '%s': bad timestamp, %s", command, exp)
            return None

        # Now get the command
        c_name = elts2[1]

        # safe_print("Get command name", c_name)
        if c_name not in ExternalCommandManager.commands:
            logger.warning("Unknown external command '%s'", command)
            return None

        # Split again based on the number of args we expect. We cannot split
        # on every ; because this character may appear in the perfdata of
        # passive check results.
        entry = ExternalCommandManager.commands[c_name]
        if entry.get('unsupported'):
            logger.warning("The external command '%s' is not supported by Shinken, it does "
                           "nothing", command)
            return None

        # A receiver only knows the host names: the arbiter takes care of the commands that
        # do not name a host or a service. It collects them in the receiver.
        if self.mode == 'receiver' and entry['global']:
            self.receiver.external_commands.append(extcmd)
            return None

        # Look if the command is purely internal or not
        internal = False
        if 'internal' in entry and entry['internal']:
            internal = True

        numargs = len(entry['args'])
        if numargs and 'service' in entry['args']:
            numargs += 1
        elts = split_semicolon(command, numargs)

        logger.debug("mode= %s, global= %s", self.mode, str(entry['global']))
        if self.mode == 'dispatcher' and entry['global']:
            if not internal:
                logger.debug("Command '%s' is a global one, we resent it to all schedulers", c_name)
                return {'global': True, 'cmd': command}

        # print "Is global?", c_name, entry['global']
        # print "Mode:", self.mode
        # print "This command have arguments:", entry['args'], len(entry['args'])

        args = []
        i = 1
        in_service = False
        tmp_host = ''
        try:
            for elt in elts[1:]:
                logger.debug("Searching for a new arg: %s (%d)", elt, i)
                val = elt.strip()
                if val.endswith('\n'):
                    val = val[:-1]

                logger.debug("For command arg: %s", val)

                if not in_service:
                    type_searched = entry['args'][i - 1]
                    # safe_print("Search for a arg", type_searched)

                    if type_searched == 'host':
                        if self.mode == 'dispatcher' or self.mode == 'receiver':
                            self.search_host_and_dispatch(val, command, extcmd)
                            return None
                        h = self.hosts.find_by_name(val)
                        if h is None:
                            if not self.add_unknown_check_result(command):
                                self.log_unknown_object(command, 'host', "host '%s'" % val)
                            return None
                        args.append(h)

                    elif type_searched == 'contact':
                        c = self.contacts.find_by_name(val)
                        if c is not None:
                            args.append(c)

                    elif type_searched == 'time_period':
                        t = self.timeperiods.find_by_name(val)
                        if t is not None:
                            args.append(t)

                    elif type_searched == 'to_bool':
                        args.append(to_bool(val))

                    elif type_searched == 'to_int':
                        args.append(to_limited_int(val, MAX_INT))

                    elif type_searched == 'id':
                        args.append(to_limited_int(val, MAX_ID))

                    elif type_searched in ('author', None):
                        args.append(val)

                    elif type_searched == 'command':
                        c = self.commands.find_by_name(val)
                        if c is not None:
                            # the find will be redone by
                            # the commandCall creation, but != None
                            # is useful so a bad command will be caught
                            args.append(val)

                    elif type_searched == 'host_group':
                        hg = self.hostgroups.find_by_name(val)
                        if hg is not None:
                            args.append(hg)

                    elif type_searched == 'service_group':
                        sg = self.servicegroups.find_by_name(val)
                        if sg is not None:
                            args.append(sg)

                    elif type_searched == 'contact_group':
                        cg = self.contactgroups.find_by_name(val)
                        if cg is not None:
                            args.append(cg)

                    # special case: service are TWO args host;service, so one more loop
                    # to get the two parts
                    elif type_searched == 'service':
                        in_service = True
                        tmp_host = val
                        if self.mode == 'dispatcher':
                            self.search_host_and_dispatch(tmp_host, command, extcmd)
                            return None

                    i += 1
                else:
                    in_service = False
                    srv_name = elt
                    if srv_name.endswith('\n'):
                        srv_name = srv_name[:-1]
                    # If we are in a receiver, bailout now.
                    if self.mode == 'receiver':
                        self.search_host_and_dispatch(tmp_host, command, extcmd)
                        return None

                    # safe_print("Got service full", tmp_host, srv_name)
                    s = self.services.find_srv_by_name_and_hostname(tmp_host, srv_name)
                    if s is None:
                        if not self.add_unknown_check_result(command):
                            self.log_unknown_object(command, 'service', "service '%s' on "
                                                    "host '%s'" % (srv_name, tmp_host))
                        return None
                    args.append(s)

        except (IndexError, ValueError, OverflowError) as exp:
            logger.warning("Malformed external command '%s': %s", command, exp)
            return None
        # safe_print('Finally got ARGS:', args)
        if len(args) == len(entry['args']):
            # safe_print("OK, we can call the command", c_name, "with", args)
            return {'global': False, 'c_name': c_name, 'args': args}
            # f = getattr(self, c_name)
            # apply(f, args)
        else:
            logger.warning("The external command '%s' is ignored: it has a missing argument, "
                           "or the name of an unknown object", command)
            return None

    @staticmethod
    def is_below(value, minimum, name, item):
        """Tell, and log, that ``value`` is too small for the setting ``name`` of ``item``."""
        if value >= minimum:
            return False
        logger.warning("The %s of '%s' cannot be %s, the command is ignored",
                       name, item.get_full_name(), value)
        return True


    # CHANGE_CONTACT_MODSATTR;<contact_name>;<value>
    def CHANGE_CONTACT_MODSATTR(self, contact, value):  # TODO
        contact.modified_service_attributes = value
        self.sched.get_and_register_status_brok(contact)

    # CHANGE_CONTACT_MODHATTR;<contact_name>;<value>
    def CHANGE_CONTACT_MODHATTR(self, contact, value):  # TODO
        contact.modified_host_attributes = value
        self.sched.get_and_register_status_brok(contact)

    # CHANGE_CONTACT_MODATTR;<contact_name>;<value>
    def CHANGE_CONTACT_MODATTR(self, contact, value):
        contact.modified_attributes = value
        self.sched.get_and_register_status_brok(contact)

    @staticmethod
    def get_all_childs(host):
        """Return the hosts that are behind ``host``, whatever the level is, once each."""
        found = {host.id: host}
        to_look = list(host.childs)
        while to_look:
            h = to_look.pop()
            if h.id not in found:
                found[h.id] = h
                to_look.extend(h.childs)
        del found[host.id]
        return list(found.values())


    # CHANGE_CONTACT_HOST_NOTIFICATION_TIMEPERIOD;<contact_name>;<notification_timeperiod>
    def CHANGE_CONTACT_HOST_NOTIFICATION_TIMEPERIOD(self, contact, notification_timeperiod):
        contact.modified_host_attributes |= DICT_MODATTR["MODATTR_NOTIFICATION_TIMEPERIOD"].value
        contact.set_notification_period('host_notification_period', notification_timeperiod)
        self.sched.get_and_register_status_brok(contact)

    # ADD_SVC_COMMENT;<host_name>;<service_description>;<persistent>;<author>;<comment>
    def ADD_SVC_COMMENT(self, service, persistent, author, comment):
        c = Comment(service, persistent, author, comment, 2, 1, 1, False, 0)
        service.add_comment(c)
        self.sched.add(c)

    # ADD_HOST_COMMENT;<host_name>;<persistent>;<author>;<comment>
    def ADD_HOST_COMMENT(self, host, persistent, author, comment):
        c = Comment(host, persistent, author, comment, 1, 1, 1, False, 0)
        host.add_comment(c)
        self.sched.add(c)

    # ACKNOWLEDGE_SVC_PROBLEM;<host_name>;<service_description>;
    # <sticky>;<notify>;<persistent>;<author>;<comment>
    def ACKNOWLEDGE_SVC_PROBLEM(self, service, sticky, notify, persistent, author, comment):
        service.acknowledge_problem(sticky, notify, persistent, author, comment)

    # ACKNOWLEDGE_HOST_PROBLEM;<host_name>;<sticky>;<notify>;<persistent>;<author>;<comment>
    # TODO: add a better ACK management
    def ACKNOWLEDGE_HOST_PROBLEM(self, host, sticky, notify, persistent, author, comment):
        host.acknowledge_problem(sticky, notify, persistent, author, comment)

    # ACKNOWLEDGE_SVC_PROBLEM_EXPIRE;<host_name>;<service_description>;
    # <sticky>;<notify>;<persistent>;<end_time>;<author>;<comment>
    def ACKNOWLEDGE_SVC_PROBLEM_EXPIRE(self, service, sticky, notify,
                                       persistent, end_time, author, comment):
        service.acknowledge_problem(sticky, notify, persistent, author, comment, end_time=end_time)

    # ACKNOWLEDGE_HOST_PROBLEM_EXPIRE;<host_name>;<sticky>;
    # <notify>;<persistent>;<end_time>;<author>;<comment>
    # TODO: add a better ACK management
    def ACKNOWLEDGE_HOST_PROBLEM_EXPIRE(self, host, sticky, notify,
                                        persistent, end_time, author, comment):
        host.acknowledge_problem(sticky, notify, persistent, author, comment, end_time=end_time)

    # CHANGE_CONTACT_SVC_NOTIFICATION_TIMEPERIOD;<contact_name>;<notification_timeperiod>
    def CHANGE_CONTACT_SVC_NOTIFICATION_TIMEPERIOD(self, contact, notification_timeperiod):
        contact.modified_service_attributes |= \
            DICT_MODATTR["MODATTR_NOTIFICATION_TIMEPERIOD"].value
        contact.set_notification_period('service_notification_period', notification_timeperiod)
        self.sched.get_and_register_status_brok(contact)

    # The values set by the 3 CHANGE_CUSTOM_*_VAR commands do not come from the
    # administrator like the ones of the configuration: they are filtered like
    # the plugin outputs, to be safe in a command line.

    # CHANGE_CUSTOM_CONTACT_VAR;<contact_name>;<varname>;<varvalue>
    def CHANGE_CUSTOM_CONTACT_VAR(self, contact, varname, varvalue):
        contact.modified_attributes |= DICT_MODATTR["MODATTR_CUSTOM_VARIABLE"].value
        contact.set_custom(varname.upper(), MacroResolver().clean_output(varvalue))
        self.sched.get_and_register_status_brok(contact)

    # CHANGE_CUSTOM_HOST_VAR;<host_name>;<varname>;<varvalue>
    def CHANGE_CUSTOM_HOST_VAR(self, host, varname, varvalue):
        host.set_modified("MODATTR_CUSTOM_VARIABLE")
        host.set_custom(varname.upper(), MacroResolver().clean_output(varvalue))
        self.sched.get_and_register_status_brok(host)

    # CHANGE_CUSTOM_SVC_VAR;<host_name>;<service_description>;<varname>;<varvalue>
    def CHANGE_CUSTOM_SVC_VAR(self, service, varname, varvalue):
        service.set_modified("MODATTR_CUSTOM_VARIABLE")
        service.set_custom(varname.upper(), MacroResolver().clean_output(varvalue))
        self.sched.get_and_register_status_brok(service)

    # CHANGE_GLOBAL_HOST_EVENT_HANDLER;<event_handler_command>
    def CHANGE_GLOBAL_HOST_EVENT_HANDLER(self, event_handler_command):
        self.conf.modified_attributes |= DICT_MODATTR["MODATTR_EVENT_HANDLER_COMMAND"].value
        self.conf.global_host_event_handler = CommandCall(self.commands, event_handler_command)
        self.conf.explode_global_conf()
        self.sched.get_and_register_update_program_status_brok()

    # CHANGE_GLOBAL_SVC_EVENT_HANDLER;<event_handler_command>
    def CHANGE_GLOBAL_SVC_EVENT_HANDLER(self, event_handler_command):
        self.conf.modified_attributes |= DICT_MODATTR["MODATTR_EVENT_HANDLER_COMMAND"].value
        self.conf.global_service_event_handler = CommandCall(self.commands, event_handler_command)
        self.conf.explode_global_conf()
        self.sched.get_and_register_update_program_status_brok()

    # CHANGE_HOST_CHECK_COMMAND;<host_name>;<check_command>
    def CHANGE_HOST_CHECK_COMMAND(self, host, check_command):
        host.set_modified("MODATTR_CHECK_COMMAND")
        host.check_command = self.hosts.create_commandcall(host, self.commands, check_command)
        self.sched.get_and_register_status_brok(host)

    # CHANGE_HOST_CHECK_TIMEPERIOD;<host_name>;<timeperiod>
    def CHANGE_HOST_CHECK_TIMEPERIOD(self, host, timeperiod):
        # TODO is timeperiod a string or a Timeperiod object?
        host.set_modified("MODATTR_CHECK_TIMEPERIOD")
        host.check_period = timeperiod
        self.sched.get_and_register_status_brok(host)

    # CHANGE_HOST_EVENT_HANDLER;<host_name>;<event_handler_command>
    def CHANGE_HOST_EVENT_HANDLER(self, host, event_handler_command):
        host.set_modified("MODATTR_EVENT_HANDLER_COMMAND")
        host.event_handler = self.hosts.create_commandcall(host, self.commands,
                                                          event_handler_command)
        self.sched.get_and_register_status_brok(host)

    def change_modified_attributes(self, item, value):
        """Give a value to ``modified_attributes`` of a host or a service.

        A bit that goes back to 0 cancels the change of an external command: the property has
        the value of the configuration again. A new bit changes the value of a switch.
        """
        changes = item.modified_attributes ^ value
        for name, modattr in DICT_MODATTR.items():
            if not name.startswith('MODATTR_') or not changes & modattr.value:
                continue
            if not value & modattr.value:
                logger.info("[%s] %s: back to the configuration", item.get_full_name(), name)
                item.reset_modified(name)
            else:
                item.set_modified(name)
                prop = item.get_modattr_property(name)
                if isinstance(getattr(item, prop, None), bool):
                    logger.info("[%s] %s: changed", item.get_full_name(), name)
                    setattr(item, prop, not getattr(item, prop))
        item.modified_attributes = value
        self.sched.get_and_register_status_brok(item)

    # CHANGE_HOST_MODATTR;<host_name>;<value>
    def CHANGE_HOST_MODATTR(self, host, value):
        self.change_modified_attributes(host, value)

    def change_notification_period(self, item, notification_timeperiod):
        item.set_modified("MODATTR_NOTIFICATION_TIMEPERIOD")
        item.notification_period = notification_timeperiod
        item.plan_waiting_notifications()
        self.sched.get_and_register_status_brok(item)

    # CHANGE_HOST_NOTIFICATION_TIMEPERIOD;<host_name>;<notification_timeperiod>
    def CHANGE_HOST_NOTIFICATION_TIMEPERIOD(self, host, notification_timeperiod):
        self.change_notification_period(host, notification_timeperiod)

    # CHANGE_MAX_HOST_CHECK_ATTEMPTS;<host_name>;<check_attempts>
    def CHANGE_MAX_HOST_CHECK_ATTEMPTS(self, host, check_attempts):
        if self.is_below(check_attempts, 1, "maximum number of check attempts", host):
            return
        host.set_modified("MODATTR_MAX_CHECK_ATTEMPTS")
        host.max_check_attempts = check_attempts
        if host.state_type == 'HARD' and host.state == 'UP' and host.attempt > 1:
            host.attempt = host.max_check_attempts
        self.sched.get_and_register_status_brok(host)

    # CHANGE_MAX_SVC_CHECK_ATTEMPTS;<host_name>;<service_description>;<check_attempts>
    def CHANGE_MAX_SVC_CHECK_ATTEMPTS(self, service, check_attempts):
        if self.is_below(check_attempts, 1, "maximum number of check attempts", service):
            return
        service.set_modified("MODATTR_MAX_CHECK_ATTEMPTS")
        service.max_check_attempts = check_attempts
        if service.state_type == 'HARD' and service.state == 'OK' and service.attempt > 1:
            service.attempt = service.max_check_attempts
        self.sched.get_and_register_status_brok(service)

    # CHANGE_NORMAL_HOST_CHECK_INTERVAL;<host_name>;<check_interval>
    def CHANGE_NORMAL_HOST_CHECK_INTERVAL(self, host, check_interval):
        if self.is_below(check_interval, 0, "check interval", host):
            return
        host.set_modified("MODATTR_NORMAL_CHECK_INTERVAL")
        old_interval = host.check_interval
        host.check_interval = check_interval
        # If there were no regular checks (interval=0), then schedule
        # a check immediately.
        if old_interval == 0 and host.active_checks_enabled:
            host.schedule(force=False, force_time=int(time.time()))
        self.sched.get_and_register_status_brok(host)

    # CHANGE_NORMAL_SVC_CHECK_INTERVAL;<host_name>;<service_description>;<check_interval>
    def CHANGE_NORMAL_SVC_CHECK_INTERVAL(self, service, check_interval):
        if self.is_below(check_interval, 0, "check interval", service):
            return
        service.set_modified("MODATTR_NORMAL_CHECK_INTERVAL")
        old_interval = service.check_interval
        service.check_interval = check_interval
        # If there were no regular checks (interval=0), then schedule
        # a check immediately.
        if old_interval == 0 and service.active_checks_enabled:
            service.schedule(force=False, force_time=int(time.time()))
        self.sched.get_and_register_status_brok(service)

    # CHANGE_RETRY_HOST_CHECK_INTERVAL;<host_name>;<check_interval>
    def CHANGE_RETRY_HOST_CHECK_INTERVAL(self, host, check_interval):
        if self.is_below(check_interval, 0, "retry interval", host):
            return
        host.set_modified("MODATTR_RETRY_CHECK_INTERVAL")
        host.retry_interval = check_interval
        self.sched.get_and_register_status_brok(host)

    # CHANGE_RETRY_SVC_CHECK_INTERVAL;<host_name>;<service_description>;<check_interval>
    def CHANGE_RETRY_SVC_CHECK_INTERVAL(self, service, check_interval):
        if self.is_below(check_interval, 0, "retry interval", service):
            return
        service.set_modified("MODATTR_RETRY_CHECK_INTERVAL")
        service.retry_interval = check_interval
        self.sched.get_and_register_status_brok(service)

    # CHANGE_SVC_CHECK_COMMAND;<host_name>;<service_description>;<check_command>
    def CHANGE_SVC_CHECK_COMMAND(self, service, check_command):
        service.set_modified("MODATTR_CHECK_COMMAND")
        service.check_command = self.services.create_commandcall(service, self.commands,
                                                                 check_command)
        self.sched.get_and_register_status_brok(service)

    # CHANGE_SVC_CHECK_TIMEPERIOD;<host_name>;<service_description>;<check_timeperiod>
    def CHANGE_SVC_CHECK_TIMEPERIOD(self, service, check_timeperiod):
        service.set_modified("MODATTR_CHECK_TIMEPERIOD")
        service.check_period = check_timeperiod
        self.sched.get_and_register_status_brok(service)

    # CHANGE_SVC_EVENT_HANDLER;<host_name>;<service_description>;<event_handler_command>
    def CHANGE_SVC_EVENT_HANDLER(self, service, event_handler_command):
        service.set_modified("MODATTR_EVENT_HANDLER_COMMAND")
        service.event_handler = self.services.create_commandcall(service, self.commands,
                                                                 event_handler_command)
        self.sched.get_and_register_status_brok(service)

    # CHANGE_SVC_MODATTR;<host_name>;<service_description>;<value>
    def CHANGE_SVC_MODATTR(self, service, value):
        self.change_modified_attributes(service, value)

    # CHANGE_SVC_NOTIFICATION_TIMEPERIOD;<host_name>;
    # <service_description>;<notification_timeperiod>
    def CHANGE_SVC_NOTIFICATION_TIMEPERIOD(self, service, notification_timeperiod):
        self.change_notification_period(service, notification_timeperiod)

    @staticmethod
    def delay_notification(item, notification_time):
        """Do not send the next problem notification of ``item`` before ``notification_time``."""
        if notification_time <= time.time():
            logger.warning("The notifications of '%s' cannot be delayed to %d: it is in the past",
                           item.get_full_name(), notification_time)
            return
        for n in item.notifications_in_progress.values():
            # Only the "master" one, not the ones that already go to the contacts
            if n.type == 'PROBLEM' and not n.contact and n.status == 'scheduled':
                n.t_to_go = max(n.t_to_go, notification_time)
                # The next check result must not send it before
                n.due_at = max(n.due_at, notification_time)


    # DELAY_HOST_NOTIFICATION;<host_name>;<notification_time>
    def DELAY_HOST_NOTIFICATION(self, host, notification_time):
        self.delay_notification(host, notification_time)

    # DELAY_SVC_NOTIFICATION;<host_name>;<service_description>;<notification_time>
    def DELAY_SVC_NOTIFICATION(self, service, notification_time):
        self.delay_notification(service, notification_time)

    # DEL_ALL_HOST_COMMENTS;<host_name>
    def DEL_ALL_HOST_COMMENTS(self, host):
        for c in host.comments:
            self.DEL_HOST_COMMENT(c.id)

    # DEL_ALL_HOST_COMMENTS;<host_name>
    def DEL_ALL_HOST_DOWNTIMES(self, host):
        for dt in host.downtimes:
            self.DEL_HOST_DOWNTIME(dt.id)

    # DEL_ALL_SVC_COMMENTS;<host_name>;<service_description>
    def DEL_ALL_SVC_COMMENTS(self, service):
        for c in service.comments:
            self.DEL_SVC_COMMENT(c.id)

    # DEL_ALL_SVC_COMMENTS;<host_name>;<service_description>
    def DEL_ALL_SVC_DOWNTIMES(self, service):
        for dt in service.downtimes:
            self.DEL_SVC_DOWNTIME(dt.id)

    # DEL_CONTACT_DOWNTIME;<downtime_id>
    def DEL_CONTACT_DOWNTIME(self, downtime_id):
        if downtime_id in self.sched.contact_downtimes:
            self.sched.contact_downtimes[downtime_id].cancel()

    # DEL_HOST_COMMENT;<comment_id>
    def DEL_HOST_COMMENT(self, comment_id):
        if comment_id in self.sched.comments:
            self.sched.comments[comment_id].can_be_deleted = True

    # DEL_HOST_DOWNTIME;<downtime_id>
    def DEL_HOST_DOWNTIME(self, downtime_id):
        if downtime_id in self.sched.downtimes:
            self.sched.downtimes[downtime_id].cancel()

    # DEL_SVC_COMMENT;<comment_id>
    def DEL_SVC_COMMENT(self, comment_id):
        if comment_id in self.sched.comments:
            self.sched.comments[comment_id].can_be_deleted = True

    # DEL_SVC_DOWNTIME;<downtime_id>
    def DEL_SVC_DOWNTIME(self, downtime_id):
        if downtime_id in self.sched.downtimes:
            self.sched.downtimes[downtime_id].cancel()

    # DISABLE_ALL_NOTIFICATIONS_BEYOND_HOST;<host_name>
    def DISABLE_ALL_NOTIFICATIONS_BEYOND_HOST(self, host):
        for child in self.get_all_childs(host):
            self.DISABLE_HOST_NOTIFICATIONS(child)
            self.DISABLE_HOST_SVC_NOTIFICATIONS(child)

    # DISABLE_CONTACTGROUP_HOST_NOTIFICATIONS;<contactgroup_name>
    def DISABLE_CONTACTGROUP_HOST_NOTIFICATIONS(self, contactgroup):
        for contact in contactgroup:
            self.DISABLE_CONTACT_HOST_NOTIFICATIONS(contact)

    # DISABLE_CONTACTGROUP_SVC_NOTIFICATIONS;<contactgroup_name>
    def DISABLE_CONTACTGROUP_SVC_NOTIFICATIONS(self, contactgroup):
        for contact in contactgroup:
            self.DISABLE_CONTACT_SVC_NOTIFICATIONS(contact)

    # DISABLE_CONTACT_HOST_NOTIFICATIONS;<contact_name>
    def DISABLE_CONTACT_HOST_NOTIFICATIONS(self, contact):
        if contact.host_notifications_enabled:
            contact.modified_attributes |= DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.modified_host_attributes |= \
                DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.host_notifications_enabled = False
            self.sched.get_and_register_status_brok(contact)

    # DISABLE_CONTACT_SVC_NOTIFICATIONS;<contact_name>
    def DISABLE_CONTACT_SVC_NOTIFICATIONS(self, contact):
        if contact.service_notifications_enabled:
            contact.modified_attributes |= DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.modified_service_attributes |= \
                DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.service_notifications_enabled = False
            self.sched.get_and_register_status_brok(contact)

    # DISABLE_EVENT_HANDLERS
    def DISABLE_EVENT_HANDLERS(self):
        if self.conf.enable_event_handlers:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_EVENT_HANDLER_ENABLED"].value
            self.conf.enable_event_handlers = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # DISABLE_FLAP_DETECTION
    def DISABLE_FLAP_DETECTION(self):
        if self.conf.enable_flap_detection:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_FLAP_DETECTION_ENABLED"].value
            self.conf.enable_flap_detection = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()
            # Is need, disable flap state for hosts and services
            for service in self.conf.services:
                if service.is_flapping:
                    service.is_flapping = False
                    service.flapping_changes = []
                    self.sched.get_and_register_status_brok(service)
            for host in self.conf.hosts:
                if host.is_flapping:
                    host.is_flapping = False
                    host.flapping_changes = []
                    self.sched.get_and_register_status_brok(host)

    # DISABLE_HOSTGROUP_HOST_CHECKS;<hostgroup_name>
    def DISABLE_HOSTGROUP_HOST_CHECKS(self, hostgroup):
        for host in hostgroup:
            self.DISABLE_HOST_CHECK(host)

    # DISABLE_HOSTGROUP_HOST_NOTIFICATIONS;<hostgroup_name>
    def DISABLE_HOSTGROUP_HOST_NOTIFICATIONS(self, hostgroup):
        for host in hostgroup:
            self.DISABLE_HOST_NOTIFICATIONS(host)

    # DISABLE_HOSTGROUP_PASSIVE_HOST_CHECKS;<hostgroup_name>
    def DISABLE_HOSTGROUP_PASSIVE_HOST_CHECKS(self, hostgroup):
        for host in hostgroup:
            self.DISABLE_PASSIVE_HOST_CHECKS(host)

    # DISABLE_HOSTGROUP_PASSIVE_SVC_CHECKS;<hostgroup_name>
    def DISABLE_HOSTGROUP_PASSIVE_SVC_CHECKS(self, hostgroup):
        for host in hostgroup:
            for service in host.services:
                self.DISABLE_PASSIVE_SVC_CHECKS(service)

    # DISABLE_HOSTGROUP_SVC_CHECKS;<hostgroup_name>
    def DISABLE_HOSTGROUP_SVC_CHECKS(self, hostgroup):
        for host in hostgroup:
            for service in host.services:
                self.DISABLE_SVC_CHECK(service)

    # DISABLE_HOSTGROUP_SVC_NOTIFICATIONS;<hostgroup_name>
    def DISABLE_HOSTGROUP_SVC_NOTIFICATIONS(self, hostgroup):
        for host in hostgroup:
            for service in host.services:
                self.DISABLE_SVC_NOTIFICATIONS(service)

    # DISABLE_HOST_AND_CHILD_NOTIFICATIONS;<host_name>
    def DISABLE_HOST_AND_CHILD_NOTIFICATIONS(self, host):
        for h in [host] + self.get_all_childs(host):
            self.DISABLE_HOST_NOTIFICATIONS(h)

    # DISABLE_HOST_CHECK;<host_name>
    def DISABLE_HOST_CHECK(self, host):
        if host.active_checks_enabled:
            host.set_modified("MODATTR_ACTIVE_CHECKS_ENABLED")
            host.disable_active_checks()
            self.sched.get_and_register_status_brok(host)

    # DISABLE_HOST_EVENT_HANDLER;<host_name>
    def DISABLE_HOST_EVENT_HANDLER(self, host):
        if host.event_handler_enabled:
            host.set_modified("MODATTR_EVENT_HANDLER_ENABLED")
            host.event_handler_enabled = False
            self.sched.get_and_register_status_brok(host)

    # DISABLE_HOST_FLAP_DETECTION;<host_name>
    def DISABLE_HOST_FLAP_DETECTION(self, host):
        if host.flap_detection_enabled:
            host.set_modified("MODATTR_FLAP_DETECTION_ENABLED")
            host.flap_detection_enabled = False
            # Maybe the host was flapping, if so, stop flapping
            if host.is_flapping:
                host.is_flapping = False
                host.flapping_changes = []
            self.sched.get_and_register_status_brok(host)

    # DISABLE_HOST_FRESHNESS_CHECKS
    def DISABLE_HOST_FRESHNESS_CHECKS(self):
        if self.conf.check_host_freshness:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_FRESHNESS_CHECKS_ENABLED"].value
            self.conf.check_host_freshness = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # DISABLE_HOST_NOTIFICATIONS;<host_name>
    def DISABLE_HOST_NOTIFICATIONS(self, host):
        if host.notifications_enabled:
            host.set_modified("MODATTR_NOTIFICATIONS_ENABLED")
            host.notifications_enabled = False
            self.sched.get_and_register_status_brok(host)

    # DISABLE_HOST_SVC_CHECKS;<host_name>
    def DISABLE_HOST_SVC_CHECKS(self, host):
        for s in host.services:
            self.DISABLE_SVC_CHECK(s)

    # DISABLE_HOST_SVC_NOTIFICATIONS;<host_name>
    def DISABLE_HOST_SVC_NOTIFICATIONS(self, host):
        for s in host.services:
            self.DISABLE_SVC_NOTIFICATIONS(s)
            self.sched.get_and_register_status_brok(s)

    # DISABLE_NOTIFICATIONS
    def DISABLE_NOTIFICATIONS(self):
        if self.conf.enable_notifications:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            self.conf.enable_notifications = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # DISABLE_PASSIVE_HOST_CHECKS;<host_name>
    def DISABLE_PASSIVE_HOST_CHECKS(self, host):
        if host.passive_checks_enabled:
            host.set_modified("MODATTR_PASSIVE_CHECKS_ENABLED")
            host.passive_checks_enabled = False
            self.sched.get_and_register_status_brok(host)

    # DISABLE_PASSIVE_SVC_CHECKS;<host_name>;<service_description>
    def DISABLE_PASSIVE_SVC_CHECKS(self, service):
        if service.passive_checks_enabled:
            service.set_modified("MODATTR_PASSIVE_CHECKS_ENABLED")
            service.passive_checks_enabled = False
            self.sched.get_and_register_status_brok(service)

    # DISABLE_PERFORMANCE_DATA
    def DISABLE_PERFORMANCE_DATA(self):
        if self.conf.process_performance_data:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_PERFORMANCE_DATA_ENABLED"].value
            self.conf.process_performance_data = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # DISABLE_SERVICEGROUP_HOST_CHECKS;<servicegroup_name>
    def DISABLE_SERVICEGROUP_HOST_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.DISABLE_HOST_CHECK(service.host)

    # DISABLE_SERVICEGROUP_HOST_NOTIFICATIONS;<servicegroup_name>
    def DISABLE_SERVICEGROUP_HOST_NOTIFICATIONS(self, servicegroup):
        for service in servicegroup:
            self.DISABLE_HOST_NOTIFICATIONS(service.host)

    # DISABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS;<servicegroup_name>
    def DISABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.DISABLE_PASSIVE_HOST_CHECKS(service.host)

    # DISABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS;<servicegroup_name>
    def DISABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.DISABLE_PASSIVE_SVC_CHECKS(service)

    # DISABLE_SERVICEGROUP_SVC_CHECKS;<servicegroup_name>
    def DISABLE_SERVICEGROUP_SVC_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.DISABLE_SVC_CHECK(service)

    # DISABLE_SERVICEGROUP_SVC_NOTIFICATIONS;<servicegroup_name>
    def DISABLE_SERVICEGROUP_SVC_NOTIFICATIONS(self, servicegroup):
        for service in servicegroup:
            self.DISABLE_SVC_NOTIFICATIONS(service)

    # DISABLE_SERVICE_FLAP_DETECTION;<host_name>;<service_description>
    def DISABLE_SERVICE_FLAP_DETECTION(self, service):
        if service.flap_detection_enabled:
            service.set_modified("MODATTR_FLAP_DETECTION_ENABLED")
            service.flap_detection_enabled = False
            # Maybe the service was flapping, if so, stop flapping
            if service.is_flapping:
                service.is_flapping = False
                service.flapping_changes = []
            self.sched.get_and_register_status_brok(service)

    # DISABLE_SERVICE_FRESHNESS_CHECKS
    def DISABLE_SERVICE_FRESHNESS_CHECKS(self):
        if self.conf.check_service_freshness:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_FRESHNESS_CHECKS_ENABLED"].value
            self.conf.check_service_freshness = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # DISABLE_SVC_CHECK;<host_name>;<service_description>
    def DISABLE_SVC_CHECK(self, service):
        if service.active_checks_enabled:
            service.set_modified("MODATTR_ACTIVE_CHECKS_ENABLED")
            service.disable_active_checks()
            self.sched.get_and_register_status_brok(service)

    # DISABLE_SVC_EVENT_HANDLER;<host_name>;<service_description>
    def DISABLE_SVC_EVENT_HANDLER(self, service):
        if service.event_handler_enabled:
            service.set_modified("MODATTR_EVENT_HANDLER_ENABLED")
            service.event_handler_enabled = False
            self.sched.get_and_register_status_brok(service)

    # DISABLE_SVC_FLAP_DETECTION;<host_name>;<service_description>
    def DISABLE_SVC_FLAP_DETECTION(self, service):
        self.DISABLE_SERVICE_FLAP_DETECTION(service)

    # DISABLE_SVC_NOTIFICATIONS;<host_name>;<service_description>
    def DISABLE_SVC_NOTIFICATIONS(self, service):
        if service.notifications_enabled:
            service.set_modified("MODATTR_NOTIFICATIONS_ENABLED")
            service.notifications_enabled = False
            self.sched.get_and_register_status_brok(service)

    # ENABLE_ALL_NOTIFICATIONS_BEYOND_HOST;<host_name>
    def ENABLE_ALL_NOTIFICATIONS_BEYOND_HOST(self, host):
        for child in self.get_all_childs(host):
            self.ENABLE_HOST_NOTIFICATIONS(child)
            self.ENABLE_HOST_SVC_NOTIFICATIONS(child)

    # ENABLE_CONTACTGROUP_HOST_NOTIFICATIONS;<contactgroup_name>
    def ENABLE_CONTACTGROUP_HOST_NOTIFICATIONS(self, contactgroup):
        for contact in contactgroup:
            self.ENABLE_CONTACT_HOST_NOTIFICATIONS(contact)

    # ENABLE_CONTACTGROUP_SVC_NOTIFICATIONS;<contactgroup_name>
    def ENABLE_CONTACTGROUP_SVC_NOTIFICATIONS(self, contactgroup):
        for contact in contactgroup:
            self.ENABLE_CONTACT_SVC_NOTIFICATIONS(contact)

    # ENABLE_CONTACT_HOST_NOTIFICATIONS;<contact_name>
    def ENABLE_CONTACT_HOST_NOTIFICATIONS(self, contact):
        if not contact.host_notifications_enabled:
            contact.modified_attributes |= DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.modified_host_attributes |= \
                DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.host_notifications_enabled = True
            self.sched.get_and_register_status_brok(contact)

    # ENABLE_CONTACT_SVC_NOTIFICATIONS;<contact_name>
    def ENABLE_CONTACT_SVC_NOTIFICATIONS(self, contact):
        if not contact.service_notifications_enabled:
            contact.modified_attributes |= DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.modified_service_attributes |= \
                DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            contact.service_notifications_enabled = True
            self.sched.get_and_register_status_brok(contact)

    # ENABLE_EVENT_HANDLERS
    def ENABLE_EVENT_HANDLERS(self):
        if not self.conf.enable_event_handlers:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_EVENT_HANDLER_ENABLED"].value
            self.conf.enable_event_handlers = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # ENABLE_FLAP_DETECTION
    def ENABLE_FLAP_DETECTION(self):
        if not self.conf.enable_flap_detection:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_FLAP_DETECTION_ENABLED"].value
            self.conf.enable_flap_detection = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # ENABLE_HOSTGROUP_HOST_CHECKS;<hostgroup_name>
    def ENABLE_HOSTGROUP_HOST_CHECKS(self, hostgroup):
        for host in hostgroup:
            self.ENABLE_HOST_CHECK(host)

    # ENABLE_HOSTGROUP_HOST_NOTIFICATIONS;<hostgroup_name>
    def ENABLE_HOSTGROUP_HOST_NOTIFICATIONS(self, hostgroup):
        for host in hostgroup:
            self.ENABLE_HOST_NOTIFICATIONS(host)

    # ENABLE_HOSTGROUP_PASSIVE_HOST_CHECKS;<hostgroup_name>
    def ENABLE_HOSTGROUP_PASSIVE_HOST_CHECKS(self, hostgroup):
        for host in hostgroup:
            self.ENABLE_PASSIVE_HOST_CHECKS(host)

    # ENABLE_HOSTGROUP_PASSIVE_SVC_CHECKS;<hostgroup_name>
    def ENABLE_HOSTGROUP_PASSIVE_SVC_CHECKS(self, hostgroup):
        for host in hostgroup:
            for service in host.services:
                self.ENABLE_PASSIVE_SVC_CHECKS(service)

    # ENABLE_HOSTGROUP_SVC_CHECKS;<hostgroup_name>
    def ENABLE_HOSTGROUP_SVC_CHECKS(self, hostgroup):
        for host in hostgroup:
            for service in host.services:
                self.ENABLE_SVC_CHECK(service)

    # ENABLE_HOSTGROUP_SVC_NOTIFICATIONS;<hostgroup_name>
    def ENABLE_HOSTGROUP_SVC_NOTIFICATIONS(self, hostgroup):
        for host in hostgroup:
            for service in host.services:
                self.ENABLE_SVC_NOTIFICATIONS(service)

    # ENABLE_HOST_AND_CHILD_NOTIFICATIONS;<host_name>
    def ENABLE_HOST_AND_CHILD_NOTIFICATIONS(self, host):
        for h in [host] + self.get_all_childs(host):
            self.ENABLE_HOST_NOTIFICATIONS(h)

    # ENABLE_HOST_CHECK;<host_name>
    def ENABLE_HOST_CHECK(self, host):
        if not host.active_checks_enabled:
            host.set_modified("MODATTR_ACTIVE_CHECKS_ENABLED")
            host.active_checks_enabled = True
            self.sched.get_and_register_status_brok(host)

    # ENABLE_HOST_EVENT_HANDLER;<host_name>
    def ENABLE_HOST_EVENT_HANDLER(self, host):
        if not host.event_handler_enabled:
            host.set_modified("MODATTR_EVENT_HANDLER_ENABLED")
            host.event_handler_enabled = True
            self.sched.get_and_register_status_brok(host)

    # ENABLE_HOST_FLAP_DETECTION;<host_name>
    def ENABLE_HOST_FLAP_DETECTION(self, host):
        if not host.flap_detection_enabled:
            host.set_modified("MODATTR_FLAP_DETECTION_ENABLED")
            host.flap_detection_enabled = True
            self.sched.get_and_register_status_brok(host)

    # ENABLE_HOST_FRESHNESS_CHECKS
    def ENABLE_HOST_FRESHNESS_CHECKS(self):
        if not self.conf.check_host_freshness:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_FRESHNESS_CHECKS_ENABLED"].value
            self.conf.check_host_freshness = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # ENABLE_HOST_NOTIFICATIONS;<host_name>
    def ENABLE_HOST_NOTIFICATIONS(self, host):
        if not host.notifications_enabled:
            host.set_modified("MODATTR_NOTIFICATIONS_ENABLED")
            host.notifications_enabled = True
            self.sched.get_and_register_status_brok(host)

    # ENABLE_HOST_SVC_CHECKS;<host_name>
    def ENABLE_HOST_SVC_CHECKS(self, host):
        for s in host.services:
            self.ENABLE_SVC_CHECK(s)

    # ENABLE_HOST_SVC_NOTIFICATIONS;<host_name>
    def ENABLE_HOST_SVC_NOTIFICATIONS(self, host):
        for s in host.services:
            self.ENABLE_SVC_NOTIFICATIONS(s)
            self.sched.get_and_register_status_brok(s)

    # ENABLE_NOTIFICATIONS
    def ENABLE_NOTIFICATIONS(self):
        if not self.conf.enable_notifications:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_NOTIFICATIONS_ENABLED"].value
            self.conf.enable_notifications = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # ENABLE_PASSIVE_HOST_CHECKS;<host_name>
    def ENABLE_PASSIVE_HOST_CHECKS(self, host):
        if not host.passive_checks_enabled:
            host.set_modified("MODATTR_PASSIVE_CHECKS_ENABLED")
            host.passive_checks_enabled = True
            self.sched.get_and_register_status_brok(host)

    # ENABLE_PASSIVE_SVC_CHECKS;<host_name>;<service_description>
    def ENABLE_PASSIVE_SVC_CHECKS(self, service):
        if not service.passive_checks_enabled:
            service.set_modified("MODATTR_PASSIVE_CHECKS_ENABLED")
            service.passive_checks_enabled = True
            self.sched.get_and_register_status_brok(service)

    # ENABLE_PERFORMANCE_DATA
    def ENABLE_PERFORMANCE_DATA(self):
        if not self.conf.process_performance_data:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_PERFORMANCE_DATA_ENABLED"].value
            self.conf.process_performance_data = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # ENABLE_SERVICEGROUP_HOST_CHECKS;<servicegroup_name>
    def ENABLE_SERVICEGROUP_HOST_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.ENABLE_HOST_CHECK(service.host)

    # ENABLE_SERVICEGROUP_HOST_NOTIFICATIONS;<servicegroup_name>
    def ENABLE_SERVICEGROUP_HOST_NOTIFICATIONS(self, servicegroup):
        for service in servicegroup:
            self.ENABLE_HOST_NOTIFICATIONS(service.host)

    # ENABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS;<servicegroup_name>
    def ENABLE_SERVICEGROUP_PASSIVE_HOST_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.ENABLE_PASSIVE_HOST_CHECKS(service.host)

    # ENABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS;<servicegroup_name>
    def ENABLE_SERVICEGROUP_PASSIVE_SVC_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.ENABLE_PASSIVE_SVC_CHECKS(service)

    # ENABLE_SERVICEGROUP_SVC_CHECKS;<servicegroup_name>
    def ENABLE_SERVICEGROUP_SVC_CHECKS(self, servicegroup):
        for service in servicegroup:
            self.ENABLE_SVC_CHECK(service)

    # ENABLE_SERVICEGROUP_SVC_NOTIFICATIONS;<servicegroup_name>
    def ENABLE_SERVICEGROUP_SVC_NOTIFICATIONS(self, servicegroup):
        for service in servicegroup:
            self.ENABLE_SVC_NOTIFICATIONS(service)

    # ENABLE_SERVICE_FRESHNESS_CHECKS
    def ENABLE_SERVICE_FRESHNESS_CHECKS(self):
        if not self.conf.check_service_freshness:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_FRESHNESS_CHECKS_ENABLED"].value
            self.conf.check_service_freshness = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # ENABLE_SVC_CHECK;<host_name>;<service_description>
    def ENABLE_SVC_CHECK(self, service):
        if not service.active_checks_enabled:
            service.set_modified("MODATTR_ACTIVE_CHECKS_ENABLED")
            service.active_checks_enabled = True
            self.sched.get_and_register_status_brok(service)

    # ENABLE_SVC_EVENT_HANDLER;<host_name>;<service_description>
    def ENABLE_SVC_EVENT_HANDLER(self, service):
        if not service.event_handler_enabled:
            service.set_modified("MODATTR_EVENT_HANDLER_ENABLED")
            service.event_handler_enabled = True
            self.sched.get_and_register_status_brok(service)

    # ENABLE_SVC_FLAP_DETECTION;<host_name>;<service_description>
    def ENABLE_SVC_FLAP_DETECTION(self, service):
        if not service.flap_detection_enabled:
            service.set_modified("MODATTR_FLAP_DETECTION_ENABLED")
            service.flap_detection_enabled = True
            self.sched.get_and_register_status_brok(service)

    # ENABLE_SVC_NOTIFICATIONS;<host_name>;<service_description>
    def ENABLE_SVC_NOTIFICATIONS(self, service):
        if not service.notifications_enabled:
            service.set_modified("MODATTR_NOTIFICATIONS_ENABLED")
            service.notifications_enabled = True
            self.sched.get_and_register_status_brok(service)

    def get_passive_check_time(self, item, date):
        """Return the date of a passive result of ``item``, None if it is too old to be used."""
        now = int(time.time())
        if date > now:
            # With this date, all the next results would be too old until then. A few seconds
            # between two clocks are normal
            if date > now + 60 and self.repeated_warnings.allows((item.my_type, item.id, 'new')):
                logger.warning("A passive result of the %s '%s' comes from the future (%s): its "
                               "date is replaced by the current one. Look at the clock of its "
                               "sender", item.my_type, item.get_full_name(), format_date(date))
            return now
        # A last check in the future comes from a wrong clock too: nothing to compare with
        if date < item.last_chk <= now:
            if self.repeated_warnings.allows((item.my_type, item.id, 'old')):
                logger.warning("A passive result of the %s '%s' is ignored: its date (%s) is "
                               "before the last check (%s)", item.my_type, item.get_full_name(),
                               format_date(date), format_date(item.last_chk))
            return None
        return date

    def process_passive_result(self, item, exit_status, plugin_output):
        # If globally disable OR locally, do not launch
        if not (item.__class__.accept_passive_checks and item.passive_checks_enabled):
            return
        result = (self.current_timestamp, exit_status, plugin_output)
        if item.has_unread_passive_result():
            # It would replace the first one, that can be an event of a volatile service
            self.sched.next_passive_results.setdefault(item, []).append(result)
        else:
            self.set_passive_result(item, *result)

    def set_passive_result(self, item, date, exit_status, plugin_output, reuse=True):
        """Give a result to the main loop of the scheduler.

        :param bool reuse: it takes the place of the check that is planned
        :return: the check that holds it, None if the result is too old
        """
        check_time = self.get_passive_check_time(item, date)
        if check_time is None:
            return None

        i = item.launch_check(time.time(), force=True, reuse=reuse)
        c = None
        for chk in item.checks_in_progress:
            if chk.id == i:
                c = chk
        # Should not be possible to not find the check, but if so, don't crash
        if not c:
            logger.error('Passive %s check failed. Cannot find the check id %s', item.my_type, i)
            return None
        # Now we 'transform the check into a result'
        # So exit_status, output and status is eaten by the host or the service
        c.exit_status = exit_status
        c.get_outputs(plugin_output, item.max_plugins_output_length)
        c.status = 'waitconsume'
        c.check_time = check_time  # we are using the external command timestamps
        # Set the corresponding check_type to passive=1
        c.set_type_passive()
        self.sched.nb_check_received += 1
        # Ok now this result will be read by scheduler the next loop
        return c

    def get_last_exit_status(self, item):
        """Return the exit status of the last result, even if the main loop did not read it."""
        results = self.sched.next_passive_results.get(item)
        if results:
            return results[-1][1]
        waiting = item.get_waiting_results()
        return waiting[-1].exit_status if waiting else item.get_current_exit_status()

    # TODO: say that check is PASSIVE
    # PROCESS_HOST_CHECK_RESULT;<host_name>;<status_code>;<plugin_output>
    def PROCESS_HOST_CHECK_RESULT(self, host, status_code, plugin_output):
        # raise a PASSIVE check only if needed
        if self.conf.log_passive_checks:
            naglog_result(
                'info', 'PASSIVE HOST CHECK: %s;%d;%s'
                % (bytes_to_unicode(host.get_name()),
                   status_code, bytes_to_unicode(plugin_output))
            )
        # A state here, for Thruk and the NSCA clients as for Nagios: 1 is DOWN. For the return code
        # of a plugin it is UP without use_aggressive_host_checking
        self.process_passive_result(host, 2 if status_code == 1 else status_code, plugin_output)

    # PROCESS_HOST_OUTPUT;<host_name>;<plugin_output>
    def PROCESS_HOST_OUTPUT(self, host, plugin_output):
        self.PROCESS_HOST_CHECK_RESULT(host, self.get_last_exit_status(host), plugin_output)

    # PROCESS_SERVICE_CHECK_RESULT;<host_name>;<service_description>;<return_code>;<plugin_output>
    def PROCESS_SERVICE_CHECK_RESULT(self, service, return_code, plugin_output):
        # raise a PASSIVE check only if needed
        if self.conf.log_passive_checks:
            naglog_result('info', 'PASSIVE SERVICE CHECK: %s;%s;%d;%s'
                          % (bytes_to_unicode(service.host.get_name()),
                             bytes_to_unicode(service.get_name()),
                             return_code, bytes_to_unicode(plugin_output)))
        self.process_passive_result(service, return_code, plugin_output)

    # PROCESS_SERVICE_CHECK_RESULT;<host_name>;<service_description>;<plugin_output>
    def PROCESS_SERVICE_OUTPUT(self, service, plugin_output):
        self.PROCESS_SERVICE_CHECK_RESULT(service, self.get_last_exit_status(service),
                                          plugin_output)

    # REMOVE_HOST_ACKNOWLEDGEMENT;<host_name>
    def REMOVE_HOST_ACKNOWLEDGEMENT(self, host):
        host.unacknowledge_problem()

    # REMOVE_SVC_ACKNOWLEDGEMENT;<host_name>;<service_description>
    def REMOVE_SVC_ACKNOWLEDGEMENT(self, service):
        service.unacknowledge_problem()

    def launch_admin_command(self, name):
        """Launch the command of the administrator that restarts or reloads Shinken.

        It checks the whole configuration first, which can take minutes, so nobody waits for
        it here: see :meth:`check_admin_command`. One at a time.

        :param str name: name of the command: ``restart-shinken`` or ``reload-shinken``
        """
        if self.admin_command is not None:
            logger.warning("I do not launch '%s': '%s' is still running", name,
                           self.admin_command[0])
            return
        cmd = self.commands.find_by_name(name)
        if not cmd:
            logger.error("Cannot restart Shinken: missing command named '%s'. Please add one",
                         name)
            return
        logger.warning("%s command : %s", name.partition('-')[0].upper(), cmd.command_line)
        # 15min max
        e = EventHandler(cmd.command_line, timeout=900)
        e.execute()
        self.admin_command = (name, e)

    def check_admin_command(self):
        """Look if the command of the administrator is over, and log its result.

        To be called at each turn of the main loop.
        """
        if self.admin_command is None:
            return
        name, e = self.admin_command
        e.check_finished(64000)
        if e.status not in ('done', 'timeout'):
            return
        self.admin_command = None
        if e.status == 'timeout' or e.exit_status != 0:
            what = 'restart Shinken' if name == 'restart-shinken' \
                else 'reload Shinken configuration'
            logger.error("Cannot %s: the '%s' command failed with the error code '%d' and the "
                         "text '%s'.", what, name, e.exit_status, e.output)
            return
        # Ok here the command succeed, we can now wait our death
        naglog_result('info', "%s" % (e.output))

    # RESTART_PROGRAM
    def RESTART_PROGRAM(self):
        self.launch_admin_command('restart-shinken')

    # Alias for Thruk's "Restart the Monitoring process" button, which
    # sends this exact command name instead of RESTART_PROGRAM.
    def RESTART_PROCESS(self):
        self.RESTART_PROGRAM()

    # RELOAD_CONFIG
    def RELOAD_CONFIG(self):
        self.launch_admin_command('reload-shinken')

    # SAVE_STATE_INFORMATION
    def SAVE_STATE_INFORMATION(self):
        self.sched.update_retention_file(forced=True)

    # SCHEDULE_AND_PROPAGATE_HOST_DOWNTIME;<host_name>;<start_time>;<end_time>;
    # <fixed>;<trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_AND_PROPAGATE_HOST_DOWNTIME(self, host, start_time, end_time,
                                             fixed, trigger_id, duration, author, comment):
        self.SCHEDULE_HOST_DOWNTIME(host, start_time, end_time, fixed, trigger_id, duration,
                                    author, comment)
        for child in self.get_all_childs(host):
            self.SCHEDULE_HOST_DOWNTIME(child, start_time, end_time, fixed, 0, duration,
                                        author, comment)

    # SCHEDULE_AND_PROPAGATE_TRIGGERED_HOST_DOWNTIME;<host_name>;<start_time>;<end_time>;<fixed>;
    # <trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_AND_PROPAGATE_TRIGGERED_HOST_DOWNTIME(self, host, start_time, end_time, fixed,
                                                       trigger_id, duration, author, comment):
        dt = self.SCHEDULE_HOST_DOWNTIME(host, start_time, end_time, fixed, trigger_id, duration,
                                         author, comment)
        for child in self.get_all_childs(host):
            self.SCHEDULE_HOST_DOWNTIME(child, start_time, end_time, fixed, dt.id, duration,
                                        author, comment)

    # SCHEDULE_CONTACT_DOWNTIME;<contact_name>;<start_time>;<end_time>;<author>;<comment>
    def SCHEDULE_CONTACT_DOWNTIME(self, contact, start_time, end_time, author, comment):
        dt = ContactDowntime(contact, start_time, end_time, author, comment)
        # The same command, a second time
        self.sched.del_contact_downtime(dt.id)
        contact.add_downtime(dt)
        self.sched.add(dt)
        self.sched.get_and_register_status_brok(contact)

    # SCHEDULE_FORCED_HOST_CHECK;<host_name>;<check_time>
    def SCHEDULE_FORCED_HOST_CHECK(self, host, check_time):
        host.schedule(force=True, force_time=check_time)
        self.sched.get_and_register_status_brok(host)

    # SCHEDULE_FORCED_HOST_SVC_CHECKS;<host_name>;<check_time>
    def SCHEDULE_FORCED_HOST_SVC_CHECKS(self, host, check_time):
        for s in host.services:
            self.SCHEDULE_FORCED_SVC_CHECK(s, check_time)
            self.sched.get_and_register_status_brok(s)

    # SCHEDULE_FORCED_SVC_CHECK;<host_name>;<service_description>;<check_time>
    def SCHEDULE_FORCED_SVC_CHECK(self, service, check_time):
        service.schedule(force=True, force_time=check_time)
        self.sched.get_and_register_status_brok(service)

    # SCHEDULE_HOSTGROUP_HOST_DOWNTIME;<hostgroup_name>;<start_time>;<end_time>;
    # <fixed>;<trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_HOSTGROUP_HOST_DOWNTIME(self, hostgroup, start_time, end_time, fixed,
                                         trigger_id, duration, author, comment):
        for host in hostgroup:
            self.SCHEDULE_HOST_DOWNTIME(host, start_time, end_time, fixed,
                                        trigger_id, duration, author, comment)

    # SCHEDULE_HOSTGROUP_SVC_DOWNTIME;<hostgroup_name>;<start_time>;<end_time>;<fixed>;
    # <trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_HOSTGROUP_SVC_DOWNTIME(self, hostgroup, start_time, end_time, fixed,
                                        trigger_id, duration, author, comment):
        for host in hostgroup:
            for s in host.services:
                self.SCHEDULE_SVC_DOWNTIME(s, start_time, end_time, fixed,
                                           trigger_id, duration, author, comment)

    # SCHEDULE_HOST_CHECK;<host_name>;<check_time>
    def SCHEDULE_HOST_CHECK(self, host, check_time):
        host.schedule(force=False, force_time=check_time)
        self.sched.get_and_register_status_brok(host)

    # SCHEDULE_HOST_DOWNTIME;<host_name>;<start_time>;<end_time>;<fixed>;
    # <trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_HOST_DOWNTIME(self, host, start_time, end_time, fixed,
                               trigger_id, duration, author, comment):
        return self.schedule_downtime(host, start_time, end_time, fixed, trigger_id, duration,
                                      author, comment)

    def schedule_downtime(self, item, start_time, end_time, fixed, trigger_id, duration, author,
                          comment):
        dt = Downtime(item, start_time, end_time, fixed, trigger_id, duration, author, comment)
        item.add_downtime(dt)
        self.sched.add(dt)
        if trigger_id != 0:
            trigger = self.sched.downtimes.get(trigger_id)
            if trigger is None or trigger.can_be_deleted:
                logger.warning("The downtime of %s '%s' by %s will never start: the downtime %d "
                               "that should trigger it does not exist here",
                               item.my_type, item.get_full_name(), author, trigger_id)
            else:
                trigger.trigger_me(dt)
                # We missed the start of the other one: it is now
                if trigger.is_in_effect and end_time >= time.time():
                    dt.enter()
        self.sched.get_and_register_status_brok(item)

        data = {
            'host_name': item.host_name,
            'start_time': start_time,
            'end_time': end_time,
            'fixed': fixed,
            'trigger_id': trigger_id,
            'duration': duration,
            'author': author,
            'comment': comment
        }
        if item.my_type == 'service':
            data['service_description'] = item.service_description
        self.sched.add_Brok(Brok('schedule_%s_downtime' % item.my_type, data))
        return dt

    # SCHEDULE_HOST_SVC_CHECKS;<host_name>;<check_time>
    def SCHEDULE_HOST_SVC_CHECKS(self, host, check_time):
        for s in host.services:
            self.SCHEDULE_SVC_CHECK(s, check_time)
            self.sched.get_and_register_status_brok(s)

    # SCHEDULE_HOST_SVC_DOWNTIME;<host_name>;<start_time>;<end_time>;
    # <fixed>;<trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_HOST_SVC_DOWNTIME(self, host, start_time, end_time, fixed,
                                   trigger_id, duration, author, comment):
        for s in host.services:
            self.SCHEDULE_SVC_DOWNTIME(s, start_time, end_time, fixed,
                                       trigger_id, duration, author, comment)

    # SCHEDULE_SERVICEGROUP_HOST_DOWNTIME;<servicegroup_name>;<start_time>;<end_time>;<fixed>;
    # <trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_SERVICEGROUP_HOST_DOWNTIME(self, servicegroup, start_time, end_time,
                                            fixed, trigger_id, duration, author, comment):
        for h in [s.host for s in servicegroup.get_services()]:
            self.SCHEDULE_HOST_DOWNTIME(h, start_time, end_time, fixed,
                                        trigger_id, duration, author, comment)

    # SCHEDULE_SERVICEGROUP_SVC_DOWNTIME;<servicegroup_name>;<start_time>;<end_time>;
    # <fixed>;<trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_SERVICEGROUP_SVC_DOWNTIME(self, servicegroup, start_time, end_time,
                                           fixed, trigger_id, duration, author, comment):
        for s in servicegroup.get_services():
            self.SCHEDULE_SVC_DOWNTIME(s, start_time, end_time, fixed,
                                       trigger_id, duration, author, comment)

    # SCHEDULE_SVC_CHECK;<host_name>;<service_description>;<check_time>
    def SCHEDULE_SVC_CHECK(self, service, check_time):
        service.schedule(force=False, force_time=check_time)
        self.sched.get_and_register_status_brok(service)


    # SCHEDULE_SVC_DOWNTIME;<host_name>;<service_description><start_time>;<end_time>;
    # <fixed>;<trigger_id>;<duration>;<author>;<comment>
    def SCHEDULE_SVC_DOWNTIME(self, service, start_time, end_time, fixed,
                              trigger_id, duration, author, comment):
        self.schedule_downtime(service, start_time, end_time, fixed, trigger_id, duration,
                               author, comment)

    # SEND_CUSTOM_HOST_NOTIFICATION;<host_name>;<options>;<author>;<comment>
    def SEND_CUSTOM_HOST_NOTIFICATION(self, host, options, author, comment):
        self.send_custom_notification(host, options, author, comment)

    def send_custom_notification(self, item, options, author, comment):
        """Notify the contacts of a host or service at once, whatever its state is.

        :param int options: sum of 1 (also the contacts of the escalations), 2
            (forced: do not look at the periods and the disabled notifications)
            and 4 (increment the notification number)
        """
        if self.is_below(options, 0, "options of the custom notification", item):
            return
        if not options & Notification.FORCED and item.notification_is_blocked_by_item('CUSTOM'):
            logger.warning("The custom notification of '%s' for '%s' is not sent: the "
                           "notifications are disabled, or it is out of the notification "
                           "period. Add 2 to the options to force it.",
                           author, item.get_full_name())
            return
        item.create_notifications('CUSTOM', int(time.time()), author, comment, options)

    # SEND_CUSTOM_SVC_NOTIFICATION;<host_name>;<service_description>;<options>;<author>;<comment>
    def SEND_CUSTOM_SVC_NOTIFICATION(self, service, options, author, comment):
        self.send_custom_notification(service, options, author, comment)

    # SET_HOST_NOTIFICATION_NUMBER;<host_name>;<notification_number>
    def SET_HOST_NOTIFICATION_NUMBER(self, host, notification_number):
        if self.is_below(notification_number, 0, "notification number", host):
            return
        host.set_notification_number(notification_number)
        self.sched.get_and_register_status_brok(host)

    # SET_SVC_NOTIFICATION_NUMBER;<host_name>;<service_description>;<notification_number>
    def SET_SVC_NOTIFICATION_NUMBER(self, service, notification_number):
        if self.is_below(notification_number, 0, "notification number", service):
            return
        service.set_notification_number(notification_number)
        self.sched.get_and_register_status_brok(service)

    # START_ACCEPTING_PASSIVE_HOST_CHECKS
    def START_ACCEPTING_PASSIVE_HOST_CHECKS(self):
        if not self.conf.accept_passive_host_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_PASSIVE_CHECKS_ENABLED"].value
            self.conf.accept_passive_host_checks = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # START_ACCEPTING_PASSIVE_SVC_CHECKS
    def START_ACCEPTING_PASSIVE_SVC_CHECKS(self):
        if not self.conf.accept_passive_service_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_PASSIVE_CHECKS_ENABLED"].value
            self.conf.accept_passive_service_checks = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # START_EXECUTING_HOST_CHECKS
    def START_EXECUTING_HOST_CHECKS(self):
        if not self.conf.execute_host_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_ACTIVE_CHECKS_ENABLED"].value
            self.conf.execute_host_checks = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # START_EXECUTING_SVC_CHECKS
    def START_EXECUTING_SVC_CHECKS(self):
        if not self.conf.execute_service_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_ACTIVE_CHECKS_ENABLED"].value
            self.conf.execute_service_checks = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # START_OBSESSING_OVER_HOST;<host_name>
    def START_OBSESSING_OVER_HOST(self, host):
        if not host.obsess_over_host:
            host.set_modified("MODATTR_OBSESSIVE_HANDLER_ENABLED")
            host.obsess_over_host = True
            self.sched.get_and_register_status_brok(host)

    # START_OBSESSING_OVER_HOST_CHECKS
    def START_OBSESSING_OVER_HOST_CHECKS(self):
        if not self.conf.obsess_over_hosts:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_OBSESSIVE_HANDLER_ENABLED"].value
            self.conf.obsess_over_hosts = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # START_OBSESSING_OVER_SVC;<host_name>;<service_description>
    def START_OBSESSING_OVER_SVC(self, service):
        if not service.obsess_over_service:
            service.set_modified("MODATTR_OBSESSIVE_HANDLER_ENABLED")
            service.obsess_over_service = True
            self.sched.get_and_register_status_brok(service)

    # START_OBSESSING_OVER_SVC_CHECKS
    def START_OBSESSING_OVER_SVC_CHECKS(self):
        if not self.conf.obsess_over_services:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_OBSESSIVE_HANDLER_ENABLED"].value
            self.conf.obsess_over_services = True
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # STOP_ACCEPTING_PASSIVE_HOST_CHECKS
    def STOP_ACCEPTING_PASSIVE_HOST_CHECKS(self):
        if self.conf.accept_passive_host_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_PASSIVE_CHECKS_ENABLED"].value
            self.conf.accept_passive_host_checks = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # STOP_ACCEPTING_PASSIVE_SVC_CHECKS
    def STOP_ACCEPTING_PASSIVE_SVC_CHECKS(self):
        if self.conf.accept_passive_service_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_PASSIVE_CHECKS_ENABLED"].value
            self.conf.accept_passive_service_checks = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # STOP_EXECUTING_HOST_CHECKS
    def STOP_EXECUTING_HOST_CHECKS(self):
        if self.conf.execute_host_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_ACTIVE_CHECKS_ENABLED"].value
            self.conf.execute_host_checks = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # STOP_EXECUTING_SVC_CHECKS
    def STOP_EXECUTING_SVC_CHECKS(self):
        if self.conf.execute_service_checks:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_ACTIVE_CHECKS_ENABLED"].value
            self.conf.execute_service_checks = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # STOP_OBSESSING_OVER_HOST;<host_name>
    def STOP_OBSESSING_OVER_HOST(self, host):
        if host.obsess_over_host:
            host.set_modified("MODATTR_OBSESSIVE_HANDLER_ENABLED")
            host.obsess_over_host = False
            self.sched.get_and_register_status_brok(host)

    # STOP_OBSESSING_OVER_HOST_CHECKS
    def STOP_OBSESSING_OVER_HOST_CHECKS(self):
        if self.conf.obsess_over_hosts:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_OBSESSIVE_HANDLER_ENABLED"].value
            self.conf.obsess_over_hosts = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # STOP_OBSESSING_OVER_SVC;<host_name>;<service_description>
    def STOP_OBSESSING_OVER_SVC(self, service):
        if service.obsess_over_service:
            service.set_modified("MODATTR_OBSESSIVE_HANDLER_ENABLED")
            service.obsess_over_service = False
            self.sched.get_and_register_status_brok(service)

    # STOP_OBSESSING_OVER_SVC_CHECKS
    def STOP_OBSESSING_OVER_SVC_CHECKS(self):
        if self.conf.obsess_over_services:
            self.conf.modified_attributes |= DICT_MODATTR["MODATTR_OBSESSIVE_HANDLER_ENABLED"].value
            self.conf.obsess_over_services = False
            self.conf.explode_global_conf()
            self.sched.get_and_register_update_program_status_brok()

    # Now the shinken specific ones
    # LAUNCH_SVC_EVENT_HANDLER;<host_name>;<service_description>
    def LAUNCH_SVC_EVENT_HANDLER(self, service):
        service.get_event_handlers(externalcmd=True)

    # LAUNCH_SVC_EVENT_HANDLER;<host_name>;<service_description>
    def LAUNCH_HOST_EVENT_HANDLER(self, host):
        host.get_event_handlers(externalcmd=True)

    # ADD_SIMPLE_HOST_DEPENDENCY;<host_name>;<host_name>
    def ADD_SIMPLE_HOST_DEPENDENCY(self, son, father):
        if not son.is_linked_with_host(father):
            logger.debug("Doing simple link between %s and %s", son.get_name(), father.get_name())
            # Flag them so the modules will know that a topology change
            # happened
            son.topology_change = True
            father.topology_change = True
            # Now do the work
            # Add a dep link between the son and the father
            son.add_host_act_dependency(father, ['w', 'u', 'd'], None, True)
            self.sched.get_and_register_status_brok(son)
            self.sched.get_and_register_status_brok(father)

    # DEL_SIMPLE_HOST_DEPENDENCY;<host_name>;<host_name>
    def DEL_HOST_DEPENDENCY(self, son, father):
        if son.is_linked_with_host(father):
            logger.debug("Removing simple link between %s and %s",
                         son.get_name(), father.get_name())
            # Flag them so the modules will know that a topology change
            # happened
            son.topology_change = True
            father.topology_change = True
            # Now do the work
            son.del_host_act_dependency(father)
            self.sched.get_and_register_status_brok(son)
            self.sched.get_and_register_status_brok(father)

    # ADD_SIMPLE_POLLER;realm_name;poller_name;address;port
    def ADD_SIMPLE_POLLER(self, realm_name, poller_name, address, port):
        if self.mode != 'dispatcher' or not self.conf.allow_add_simple_poller:
            logger.warning("ADD_SIMPLE_POLLER refused for the poller '%s' (%s): this command "
                           "needs allow_add_simple_poller=1 in the configuration of the arbiter",
                           poller_name, address)
            return
        logger.debug("I need to add the poller (%s, %s, %s, %s)",
                     realm_name, poller_name, address, port)

        # First we look for the realm
        r = self.conf.realms.find_by_name(realm_name)
        if r is None:
            logger.debug("Sorry, the realm %s is unknown", realm_name)
            return

        logger.debug("We found the realm: %s", str(r))
        # TODO: backport this in the config class?
        # We create the PollerLink object
        t = {'poller_name': poller_name, 'address': address, 'port': port}
        p = PollerLink(t)
        p.fill_default()
        p.prepare_for_conf()
        parameters = {'max_plugins_output_length': self.conf.max_plugins_output_length}
        p.add_global_conf_parameters(parameters)
        self.arbiter.conf.pollers[p.id] = p
        self.arbiter.dispatcher.elements.append(p)
        self.arbiter.dispatcher.satellites.append(p)
        r.pollers.append(p)
        r.count_pollers()
        r.fill_potential_satellites_by_type('pollers')
        logger.debug("Poller %s added", poller_name)
        logger.debug("Potential %s", str(r.get_potential_satellites_by_type('poller')))
