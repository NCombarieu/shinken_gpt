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

import datetime
import fcntl
import logging
import multiprocessing
import sys
import os
import stat
import threading
import time
from collections import deque
from logging import Handler, Formatter, StreamHandler, NOTSET, FileHandler
from logging.handlers import TimedRotatingFileHandler

from .brok import Brok

try:
    from shinken.misc.termcolor import cprint, colored
except (SyntaxError, ImportError) as exp:
    # Outch can't import a cprint, do a simple print
    def cprint(s, color='', end=''):
        print(s)

    def colored(text, color=None, on_color=None, attrs=None):
        return text


# obj = None
# name = None
human_timestamp_log = False

_brokhandler_ = None


defaultFormatter = Formatter('[%(created)i] %(levelname)s: %(message)s')
defaultFormatter_named = Formatter('[%(created)i] %(levelname)s: [%(name)s] %(message)s')
humanFormatter = Formatter('[%(asctime)s] %(levelname)s: %(message)s', '%a %b %d %H:%M:%S %Y')
humanFormatter_named = Formatter('[%(asctime)s] %(levelname)s: [%(name)s] %(message)s',
                                 '%a %b %d %H:%M:%S %Y')
nagFormatter = Formatter('[%(created)i] %(message)s')

class BrokHandler(Handler):
    """
    This log handler is forwarding log messages as broks to the broker.

    Only messages of level higher than DEBUG are send to other
    satellite to not risk overloading them.
    """

    def __init__(self, broker):
        # Only messages of level INFO or higher are passed on to the
        # broker. Other handlers have a different level.
        Handler.__init__(self, logging.INFO)
        self._broker = broker

    def emit(self, record):
        try:
            msg = self.format(record)
            brok = Brok('log', {'log': msg + '\n'})
            self._broker.add(brok)
        except Exception:
            self.handleError(record)


class ColorStreamHandler(StreamHandler):
    """Console handler of the ``Shinken`` logger.

    Each record is written once, as text, on the handler stream (stdout by
    default). ANSI colors are only added when the stream is a terminal, so
    that ``podman logs``, journald or a redirected output stay readable.
    """

    colors = {'DEBUG': 'cyan', 'INFO': 'magenta',
              'WARNING': 'yellow', 'CRITICAL': 'magenta', 'ERROR': 'red'}

    def _use_colors(self):
        isatty = getattr(self.stream, 'isatty', None)
        try:
            return bool(isatty and isatty())
        except (ValueError, OSError):  # closed stream
            return False

    def emit(self, record):
        try:
            msg = self.format(record)
            if self._use_colors():
                msg = colored(msg, self.colors.get(record.levelname))
            try:
                self.stream.write(msg + self.terminator)
            except UnicodeEncodeError:
                # Console that cannot render the message: degrade, never
                # print a bytes representation
                encoding = getattr(self.stream, 'encoding', None) or 'ascii'
                self.stream.write(msg.encode(encoding, 'replace').decode(encoding) +
                                  self.terminator)
            self.flush()
        except Exception:
            self.handleError(record)


class LogFileHandler(TimedRotatingFileHandler):
    """ A log file renamed at midnight, shared by a daemon and the processes it forked.

    The first of them that logs after midnight renames the file, the others only have
    to open the new one. When the file cannot be changed, the lines go on in the current
    one: a line is never lost because of the rotation.
    """

    # Seconds before the next try, when the file cannot be changed
    retry_period = 60

    def __init__(self, path, when='midnight', backupCount=5):
        TimedRotatingFileHandler.__init__(self, path, when, backupCount=backupCount)
        # Not a pipe nor /dev/stdout
        self.can_be_renamed = stat.S_ISREG(os.fstat(self.stream.fileno()).st_mode)
        self.has_warned = False


    def shouldRollover(self, record):
        # The method of the parent looks at the path twice. When another process renames the
        # file in the meantime, it takes it for a special file and waits for the next day
        now = time.time()
        if self.rolloverAt > now + 2 * self.interval:
            # It was computed while the clock was in the future
            self.rolloverAt = self.computeRollover(int(now))
        return self.can_be_renamed and now >= self.rolloverAt


    def doRollover(self):
        error = None
        try:
            # A new descriptor: a lock on ours would be shared with the forked processes
            with open(self.baseFilename, 'a') as current:
                changed = self._change_file(self._lock(current))
        except OSError as exp:
            changed, error = False, exp
        now = int(time.time())
        if not changed:
            self.rolloverAt = now + self.retry_period
        elif self.rolloverAt <= now:
            # When it was not up to us to rename the file, the next time is still to compute
            self.rolloverAt = self.computeRollover(now)
        if error and not self.has_warned:
            # Only in this file: logging it, with this handler locked, could block another one
            FileHandler.emit(self, logging.makeLogRecord({
                'name': logger.name, 'levelno': logging.WARNING, 'levelname': 'WARNING',
                'msg': 'Cannot change the log file at midnight, going on in this one: %s',
                'args': (error,)}))
        self.has_warned = error is not None


    def rotation_filename(self, default_name):
        # The parent takes 24 hours away: the name is one day too early when the first line after
        # midnight comes after the end of the summer time
        if self.when != 'MIDNIGHT':
            return default_name
        day = datetime.date.fromtimestamp(self.rolloverAt) - datetime.timedelta(days=1)
        return '%s.%s' % (self.baseFilename, day)


    @staticmethod
    def _lock(current):
        """ Tell whether we are the only process that can rename the file """
        try:
            fcntl.flock(current, fcntl.LOCK_EX)
        except OSError:
            # Not on all the file systems: some of the network ones have no locks
            return False
        return True


    def _change_file(self, locked):
        """ Rename the file, or only open the new one if another process did it.

        Return False if it is to be done later.
        """
        previous = self.stream
        if previous is None or not os.path.samestat(os.stat(self.baseFilename),
                                                    os.fstat(previous.fileno())):
            self.stream = self._open()
        elif not locked and multiprocessing.parent_process() is not None:
            # Two processes could rename it at the same time: leave this to the daemon
            return False
        elif self.when == 'MIDNIGHT' and os.path.exists(self.rotation_filename(None)):
            # Already renamed today. The parent class of Python 3.11.2, the one of Debian 12,
            # would remove that file, with all the lines of yesterday
            return True
        else:
            # The parent class closes our file before it knows whether it can open a new one
            self.stream = None
            try:
                TimedRotatingFileHandler.doRollover(self)
            finally:
                if self.stream is None:
                    self.stream = previous
        if previous is not None and previous is not self.stream:
            previous.close()
        return True


class Log(logging.Logger):
    """
    Shinken logger class, wrapping access to Python logging standard library.
    See : https://docs.python.org/2/howto/logging.html#logging-flow for more detail about
    how log are handled"""

    def __init__(self, name="Shinken", level=NOTSET, log_set=False):
        logging.Logger.__init__(self, name, level)
        self.requested_level = level
        # The one of the command line, if any
        self.forced_level = None
        # Bounded: no memory leak please
        self.pre_log_buffer = deque(maxlen=500)
        self.log_set = log_set


    def setLevel(self, level):
        """ Set the level asked for by log_level or by the command line.

        It is the one of the console. The broks and the files never get less than INFO: this
        history is looked for once the problem is there. They get DEBUG when asked for.
        """
        if not isinstance(level, int):
            level = getattr(logging, level, None)
            if not isinstance(level, int):
                raise TypeError('log level must be an integer')
        # The one asked for: self.level can be lower
        self.requested_level = level
        # Never above INFO, for the brok handler. The method of the parent also forgets
        # the answers that isEnabledFor() keeps in its cache
        logging.Logger.setLevel(self, min(level, logging.INFO))
        for handler in self.handlers:
            if not isinstance(handler, (BrokHandler, FileHandler)):
                handler.setLevel(level)


    def load_obj(self, object, name_=None):
        """ We load the object where we will put log broks
        with the 'add' method

        It replaces the object given before: the brokers and the receivers call
        this for each new configuration, and must not send each line several times.
        """
        global _brokhandler_
        for handler in list(self.handlers):
            if isinstance(handler, BrokHandler):
                self.removeHandler(handler)
        _brokhandler_ = BrokHandler(object)
        if name_ is not None or self.name is not None:
            if name_ is not None:
                self.name = name_
            # We need to se the name format to all other handlers
            for handler in self.handlers:
                handler.setFormatter(defaultFormatter_named)
            _brokhandler_.setFormatter(defaultFormatter_named)
        else:
            _brokhandler_.setFormatter(defaultFormatter)
        self.addHandler(_brokhandler_)


    def register_local_log(self, path, level=None, purge_buffer=True):
        """The shinken logging wrapper can write to a local file if needed
        and return the file descriptor so we can avoid to
        close it.

        Add logging to a local log-file.

        The file will be rotated once a day, see LogFileHandler
        """
        self.log_set = True
        handler = LogFileHandler(path)
        if level is not None:
            handler.setLevel(level)
        if self.name is not None:
            handler.setFormatter(defaultFormatter_named)
        else:
            handler.setFormatter(defaultFormatter)
        self.addHandler(handler)

        # Ok now unstack all previous logs
        if purge_buffer:
            self.flush_pre_log_buffer(handler)

        # Todo : Do we need this now we use logging?
        return handler.stream.fileno()


    def register_debug_file(self, path):
        """ Write all the messages in this file too, from the first one """
        handler = FileHandler(path, 'w')
        handler.setFormatter(defaultFormatter_named)
        self.addHandler(handler)
        # The other messages kept until now are still to be logged
        for record, already_logged in self.pre_log_buffer:
            if already_logged:
                handler.handle(record)


    def set_human_format(self, on=True):
        """
        Set the output as human format.

        If the optional parameter `on` is False, the timestamps format
        will be reset to the default format.
        """
        global human_timestamp_log
        human_timestamp_log = bool(on)

        # Apply/Remove the human format to all handlers except the brok one.
        for handler in self.handlers:
            if isinstance(handler, BrokHandler):
                continue

            if self.name is not None:
                handler.setFormatter(human_timestamp_log and humanFormatter_named or
                                     defaultFormatter_named)
            else:
                handler.setFormatter(human_timestamp_log and humanFormatter or defaultFormatter)


    # The messages logged before the log file is known are kept for it, with the ones
    # refused because log_level was not read yet
    def isEnabledFor(self, level):
        return not self.log_set or logging.Logger.isEnabledFor(self, level)


    def handle(self, record):
        if not self.log_set:
            enabled = logging.Logger.isEnabledFor(self, record.levelno)
            self.pre_log_buffer.append((record, enabled))
            if not enabled:
                return
        logging.Logger.handle(self, record)


    def flush_pre_log_buffer(self, new_handler=None):
        """ The level is known, and the log file if there is one: log the messages kept
        until now. The ones already logged only go to the new handler """
        self.log_set = True
        while self.pre_log_buffer:
            record, already_logged = self.pre_log_buffer.popleft()
            if not self.isEnabledFor(record.levelno):
                continue
            if not already_logged:
                self.handle(record)
            elif new_handler is not None and record.levelno >= new_handler.level:
                new_handler.handle(record)


# --- create the main logger ---
logging.setLoggerClass(Log)
logger = logging.getLogger('Shinken')
# The loggers of the libraries stay ordinary ones: nothing kept for a log file, own level
logging.setLoggerClass(logging.Logger)
if hasattr(sys.stdout, 'isatty'):
    csh = ColorStreamHandler(sys.stdout)
    if logger.name is not None:
        csh.setFormatter(defaultFormatter_named)
    else:
        csh.setFormatter(defaultFormatter)
    logger.addHandler(csh)


# The HTTP threads of a daemon write in the log while it starts its workers and its
# modules. In a process forked in the middle of a line, the stream of the handler would stay
# locked for ever by a thread that does not exist there: it would hang at its first message.
# Its other locks are made new by the logging module.
_locked_for_fork = threading.local()


def _lock_handlers_before_fork():
    held = _locked_for_fork.handlers = []
    for handler in logger.handlers + logging.getLogger().handlers:
        # Bounded: nobody may read the console any more, this must not block the daemon
        if handler.lock and handler.lock.acquire(timeout=1):
            held.append(handler)


def _unlock_handlers_after_fork():
    for handler in _locked_for_fork.handlers:
        handler.release()


os.register_at_fork(before=_lock_handlers_before_fork,
                    after_in_parent=_unlock_handlers_after_fork)


def naglog_result(level, result, *args):
    """
    Function use for old Nag compatibility. We to set format properly for this call only.

    Dirty Hack to keep the old format, we should have another logger and
    use one for Shinken logs and another for monitoring data
    """
    prev_formatters = []
    for handler in logger.handlers:
        prev_formatters.append(handler.formatter)
        handler.setFormatter(nagFormatter)

    log_fun = getattr(logger, level)

    if log_fun:
        # The caller of this function is the one worth a mention
        log_fun(result, stacklevel=2)

    for index, handler in enumerate(logger.handlers):
        handler.setFormatter(prev_formatters[index])
