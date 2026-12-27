#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# Copyright (C) 2009-2012:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel@goebel-consult.de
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

"""Scheduler retention module storing the state in a pickle file.

Python 3 port of the historical ``pickle-retention-file-scheduler`` module.
The scheduler calls:

* ``hook_save_retention`` every ``retention_update_interval`` minutes and
  when it stops: the data returned by ``Scheduler.get_retention_data()``
  (states, outputs, acknowledgements, downtimes, comments, notifications in
  progress...) is pickled to ``path``. The file is written atomically
  (temporary file in the same directory, fsync, then rename), so a crash
  never leaves a truncated retention file behind;
* ``hook_load_retention`` when it starts: the file is read back and handed
  to ``Scheduler.restore_retention_data()``.

The previous file is kept as ``<path>.bak``. A file that cannot be read is never
overwritten: it is renamed ``<path>.corrupt-<date>`` and the previous one is loaded.

Several schedulers can share the file, and should: a spare one, or one that gets the hosts of
another, finds their states in it. Each one replaces what is about its own hosts and keeps the
rest, see ``merge()``. It holds a lock on ``<path>.lock`` meanwhile.

Reading goes through the restricted unpickler of Shinken (only the classes
allowed by :mod:`shinken.safepickle` can be built). Files written by
Shinken 2.4 on Python 2 are supported: their byte strings are decoded as
UTF-8, falling back to latin-1 for each string that is not valid UTF-8, so
accented outputs and comments are preserved.
"""

import contextlib
import errno
import fcntl
import glob
import io
import os
import pickle
import tempfile
import threading
import time

from shinken.basemodule import BaseModule
from shinken.log import logger
from shinken.safepickle import SafeUnpickler

properties = {
    'daemons': ['scheduler'],
    'type': 'pickle_retention_file',
    'external': False,
    'phases': ['retention'],
}

DEFAULT_PATH = '/var/lib/shinken/retention.dat'
# Protocol 2 is the highest one Python 2 can read: keep it by default so
# that a retention file can still be read after a rollback to Shinken 2.4.
DEFAULT_PROTOCOL = 2
# Number of bad files kept, for each reason
MAX_BAD_FILES = 3
# Seconds that a scheduler waits for its turn: each one reads and writes the states of all, a
# second for 20,000 services. It is killed 60 seconds after the request to stop
LOCK_TIMEOUT = 45
# Seconds that a scheduler waits for the file before it starts without the states: when a machine
# dies, a server of NFS keeps what it had opened for 90 seconds, and so does one that restarts.
# After a power cut, the server may start after the scheduler
LOAD_TIMEOUT = 120
# Seconds between its questions to a server that is not there: systemd removes an automount after
# 5 errors in 10 seconds
RETRY_DELAY = 5
# Seconds that a scheduler with new hosts leaves to the one that had them to save their states:
# an arbiter gives them their configurations at the same time, and it takes a second to stop
MOVE_DELAY = 2
# Seconds after which the states of a host whose scheduler does not save any more are forgotten,
# while the others save theirs
MAX_AGE = 30 * 86400
# What happened to a host since its scheduler saved it, see merge()
GIVEN_BACK, LEFT = 'given back', 'left'

# Python 2 module names that may appear in pickles written by Python 2.
_PY2_MODULE_ALIASES = {
    'copy_reg': 'copyreg',
    '__builtin__': 'builtins',
}


def get_instance(plugin):
    """Called by the modules manager to build the module instance."""
    logger.debug("[PickleRetention] Get a pickle retention module for plugin %s",
                 plugin.get_name())
    return PickleRetentionFile(plugin)


def _safe_find_class(module, name):
    """Resolve a pickled global through the Shinken whitelist."""
    return SafeUnpickler.find_class(_PY2_MODULE_ALIASES.get(module, module), name)


class _RestrictedUnpickler(pickle.Unpickler):
    """Fast (C) unpickler restricted to the Shinken whitelist."""

    def find_class(self, module, name):
        return _safe_find_class(module, name)


class _Py2RestrictedUnpickler(pickle._Unpickler):
    """Pure Python unpickler for Python 2 retention files.

    Python 2 ``str`` values are pickled as raw bytes (``STRING``,
    ``BINSTRING`` and ``SHORT_BINSTRING`` opcodes) without any encoding
    information. Each of them is decoded as UTF-8 when possible (Shinken
    configurations and plugin outputs are usually UTF-8), and as latin-1
    otherwise: the decision is made string by string, so one latin-1 output
    does not corrupt the accents of all the other strings of the file.
    """

    def __init__(self, file):
        super().__init__(file, encoding='utf-8')

    def _decode_string(self, value):
        try:
            return value.decode('utf-8')
        except UnicodeDecodeError:
            return value.decode('latin-1')

    def find_class(self, module, name):
        return _safe_find_class(module, name)


def load_retention_bytes(data):
    """Unpickle retention data written by Shinken (Python 3 or Python 2).

    The fast C unpickler is tried first; it handles every file written by
    Python 3 and the Python 2 files containing only UTF-8 text. Python 2
    files with other encodings are read again with the per-string decoder.
    """
    try:
        return _RestrictedUnpickler(io.BytesIO(data), encoding='utf-8').load()
    except UnicodeDecodeError:
        logger.info("[PickleRetention] Retention data has non UTF-8 strings (Python 2 file?), "
                    "decoding them as latin-1")
    if not hasattr(pickle._Unpickler, '_decode_string'):
        # Very old interpreter without the hook: whole-file latin-1 fallback.
        return _RestrictedUnpickler(io.BytesIO(data), encoding='latin-1').load()
    return _Py2RestrictedUnpickler(io.BytesIO(data)).load()


def ask_file_system(path, to_load=False):
    """Ask a question to the file system of ``path``. Raise an ``OSError`` if its server is down.

    It always goes to the server, unlike the opening of a file. With the option ``soft`` or an
    automount, a server that is starting is an error: to load the states, ask it again.
    """
    end = time.monotonic() + (LOAD_TIMEOUT if to_load else 0)
    while True:
        try:
            os.statvfs(os.path.dirname(os.path.abspath(path)))
        except FileNotFoundError:
            pass  # this folder will be created
        except OSError as exp:
            if time.monotonic() >= end or isinstance(exp, PermissionError):
                raise
            time.sleep(RETRY_DELAY)
            continue
        return


class FileLock(object):
    """Lock between processes, and threads: ``with FileLock(path):``.

    The system releases it if the process is killed. When it is not possible to have it, or not
    before ``LOCK_TIMEOUT``, there is a warning and the work is done without it. A thread asks for
    it, because on a network file system the answer may never come.

    If the server of this file system is down, the work would block the scheduler until it is back:
    an ``OSError`` is raised instead. If this error does not come from the file system, which is
    mounted with the option ``hard``, the next saves do not wait as long as the thread does.
    """

    # Path -> the thread that waits for a server that does not answer
    waiting = {}

    def __init__(self, path, to_load=False):
        self.path = path
        self.to_load = to_load
        self.fd = None
        self.answered = False
        self.error = 'no answer in %d seconds' % LOCK_TIMEOUT
        self.abandoned = False
        self.mutex = threading.Lock()

    def __enter__(self):
        thread = self.waiting.get(self.path)
        if self.to_load or thread is None or not thread.is_alive():
            thread = threading.Thread(target=self.wait, daemon=True)
            try:
                thread.start()
                thread.join(LOCK_TIMEOUT)
                if self.to_load and not self.answered:
                    thread.join(LOAD_TIMEOUT - LOCK_TIMEOUT)
            except RuntimeError as exp:  # no more threads
                self.error = exp
        with self.mutex:
            self.abandoned = self.fd is None
        if not self.answered and thread.is_alive():
            self.waiting[self.path] = thread
            raise TimeoutError(errno.ETIMEDOUT, 'The file system does not answer', self.path)
        if not self.answered and isinstance(self.error, OSError):
            raise self.error
        if self.abandoned:
            logger.warning("[PickleRetention] Cannot lock %s: %s. If two schedulers save their "
                           "states now, the ones of the first may be lost", self.path, self.error)

    def wait(self):
        fd = None
        try:
            ask_file_system(self.path, self.to_load)
            self.answered = True
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as exp:
            self.error = exp
            if fd is not None:
                os.close(fd)
            return
        with self.mutex:
            if not self.abandoned:
                self.fd = fd
                return
        self.release(fd)

    @staticmethod
    def release(fd):
        # A process forked meanwhile has a copy of the descriptor: closing ours is not enough
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    def __exit__(self, *_):
        if self.fd is not None:
            self.release(self.fd)


class PickleRetentionFile(BaseModule):
    """Scheduler module saving/loading the retention data in a pickle file.

    Parameters: ``path`` (default ``/var/lib/shinken/retention.dat``) and
    ``pickle_protocol`` (default 2, readable by Shinken 2.4 / Python 2).
    """

    # Path -> the names of the hosts that this process has, or has just had
    saved_hosts = {}
    # Path -> the states that could not be saved before the load of a new configuration
    unsaved = {}

    def __init__(self, modconf):
        BaseModule.__init__(self, modconf)
        self.path = getattr(modconf, 'path', DEFAULT_PATH) or DEFAULT_PATH
        # There is an instance for each configuration that the scheduler receives
        self.received = time.time()
        # Who saved each host, in the file that we read or wrote the last. See merge()
        self.savers = {}
        try:
            self.protocol = int(getattr(modconf, 'pickle_protocol', DEFAULT_PROTOCOL))
        except (TypeError, ValueError):
            self.protocol = DEFAULT_PROTOCOL
        if not 2 <= self.protocol <= pickle.HIGHEST_PROTOCOL:
            logger.warning("[PickleRetention] Invalid pickle_protocol %s, using %d",
                           self.protocol, DEFAULT_PROTOCOL)
            self.protocol = DEFAULT_PROTOCOL

    def init(self):
        logger.info("[PickleRetention] Retention file: %s", self.path)

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------
    def hook_save_retention(self, daemon):
        """Called by the scheduler to save its retention data."""
        self.update_retention_objects(daemon)

    def write_retention_file(self, all_data):
        """Atomically replace ``self.path`` with the pickled ``all_data``."""
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix='.%s.' % os.path.basename(self.path),
                                        suffix='.tmp', dir=directory)
        try:
            with os.fdopen(fd, 'wb') as tmp_file:
                pickle.dump(all_data, tmp_file, protocol=self.protocol)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            self.keep_previous_file()
            os.replace(tmp_path, self.path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        try:
            dir_fd = os.open(directory, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            os.close(dir_fd)

    def keep_previous_file(self):
        """Keep the current file as ``<path>.bak``, without a moment when it is missing."""
        backup = self.path + '.bak'
        try:
            if os.path.exists(self.path):
                if os.path.exists(backup):
                    os.unlink(backup)
                os.link(self.path, backup)
        except OSError as exp:
            # Some file systems do not have hard links
            logger.debug("[PickleRetention] Cannot keep the previous file as %s: %s", backup, exp)

    @staticmethod
    def has_other_schedulers(sched):
        """The configuration has several schedulers, spares included. They may use this file."""
        return getattr(getattr(sched, 'conf', None), 'nb_schedulers', 1) > 1

    @staticmethod
    def gave_its_configuration_back(sched):
        """The arbiter asked this scheduler to stop: another one has its hosts, or will."""
        return (not getattr(sched, 'must_run', True) and
                getattr(getattr(sched, 'sched_daemon', None), 'cur_conf', sched) is None)

    def lock_if(self, needed, to_load=False):
        return FileLock(self.path + '.lock', to_load) if needed else contextlib.nullcontext()

    @staticmethod
    def is_recent(saver, interval, date):
        """The scheduler that saved this had no reason to save again before this date.

        A turn of its main loop, that should last a second, is often a bit longer.
        """
        return abs(date - saver[1]) < interval * 60 * 1.25 + 60

    @staticmethod
    def other_schedulers(conf):
        return set(getattr(conf, 'scheduler_names', ())) - {getattr(conf, 'made_for', None)}

    @staticmethod
    def last_save(data):
        """The date of the last save of the file. It is not now: everything was maybe stopped."""
        dates = (data.get('schedulers', {}).values()
                 or [saver[1] for saver in data.get('savers', {}).values()])
        return min(time.time(), max(dates, default=time.time()))

    def out_of_date(self, data, conf):
        """Return the hosts that went to a scheduler with another file: it should have saved them
        here since. A spare one had some of them for a scheduler that never saves here.

        This is counted up to the last save of the file: everything was maybe stopped since. But
        a scheduler that does not work any more saves nothing, and is maybe alone here: then
        count up to now, and leave an hour to the other one to receive and load the hosts. A
        spare one is not alone if the scheduler that it replaced saves here.
        """
        last, schedulers = self.last_save(data), data.get('schedulers', ())
        interval, forgotten = conf.retention_update_interval, set()
        for host, saver in data.get('savers', {}).items():
            received, saved, name, made_for, moved = saver
            # The clock of the other machine was maybe ahead
            saver = (received, min(saved, time.time()), name, made_for, moved)
            elsewhere = name != made_for and made_for not in schedulers
            if moved and (elsewhere or moved == GIVEN_BACK and name == made_for):
                recent = self.is_recent(saver, max(interval, 60), time.time())
            else:
                recent = not (moved or elsewhere) or self.is_recent(saver, interval, last)
            if not recent:
                forgotten.add(host)
        return forgotten

    def merge(self, data, others, conf, given_back):
        """Return ``data`` with the states that the file has for the hosts of other schedulers.

        A scheduler replaces all that is about its own hosts. But maybe another one received
        them after it, while it was frozen or cut from the arbiter: this one is right, and its
        states stay as long as it saves. The other hosts are forgotten when they are not in the
        configuration any more, when they are out of date, or after ``MAX_AGE``.

        In the file, ``schedulers`` has the date of the last save of each scheduler. For each
        host, ``savers`` has when its scheduler received its configuration, when it saved the
        host, its name, the one of the scheduler that it replaces if it is a spare one, and:

        * nothing: it has the host;
        * ``GIVEN_BACK``: the arbiter asked it to stop, another one has the host or will;
        * ``LEFT``: it works without the host, or it is not in the configuration any more.

        The older versions ignore all this. The hosts that left are apart, in ``left``: after a
        rollback, a scheduler that gets them back must not find their old states.

        :param dict data: what this scheduler saves, see ``Scheduler.get_retention_data()``
        :param dict others: the content of the file
        :param conf: its configuration, that names the other schedulers and their hosts
        :param given_back: the arbiter asked it to stop
        """
        now = time.time()
        savers = others.get('savers', {})
        forgotten, oldest = self.out_of_date(others, conf), self.last_save(others) - MAX_AGE
        kept, newer = {}, 0
        for name in others['hosts']:
            if name in forgotten:
                continue
            saver = savers.get(name, (0, now, None, None, ''))
            received, saved, *owner, moved = saver
            if name in data['hosts']:
                # The date alone is not enough: the main loop may have been blocked for long
                if (received <= self.received or moved == GIVEN_BACK or saver ==
                        self.savers.get(name) and
                        not self.is_recent(saver, conf.retention_update_interval, now)):
                    continue
                newer += 1
            elif saved < oldest:
                continue
            elif received <= self.received:  # else our configuration is maybe the old one
                if name not in conf.other_elements:
                    continue
                if moved != LEFT and owner[1] not in self.other_schedulers(conf):
                    saver = (received, min(now, self.received), *owner, LEFT)
                elif (not moved and owner[0] == conf.instance_name
                      and owner[1] not in others.get('schedulers', ())):
                    # A spare one that was stopped while it worked, and works for another one now.
                    # With a common file, the host waits for its scheduler, that is maybe dead too
                    saver = (received, saved, *owner, GIVEN_BACK)
            kept[name] = saver
        if newer:
            logger.info("[PickleRetention] Another scheduler received %d of my %d hosts after me: "
                        "I keep the states that it saved", newer, len(data['hosts']))
        # The contacts and the program are the same for all the schedulers
        merged = dict(others if newer else data)
        merged['schedulers'] = {name: min(date, now)
                                for name, date in others.get('schedulers', {}).items()
                                if date > oldest}
        merged['schedulers'][conf.instance_name] = now
        mine = (self.received, now, conf.instance_name, conf.made_for,
                GIVEN_BACK if given_back else '')
        merged['savers'] = {**dict.fromkeys(data['hosts'], mine), **kept}
        merged['hosts'] = {**data['hosts'], **{name: others['hosts'][name] for name in kept}}
        merged['services'] = {key: service for key, service in data['services'].items()
                              if key[0] not in kept}
        merged['services'].update((key, service) for key, service in others['services'].items()
                                  if key[0] in kept)
        left = self.take_hosts(merged, {name for name, saver in kept.items() if saver[4] == LEFT})
        if left['hosts']:
            merged['left'] = left
        return merged

    @staticmethod
    def take_hosts(data, names):
        """Remove these hosts and their services from ``data``, and return them."""
        return {'hosts': {name: data['hosts'].pop(name) for name in names & set(data['hosts'])},
                'services': {key: data['services'].pop(key) for key in list(data['services'])
                             if key[0] in names}}

    def update_retention_objects(self, sched):
        """Save ``sched.get_retention_data()``; return True on success."""
        logger.debug("[PickleRetention] Updating the retention file")
        shared = self.has_other_schedulers(sched)
        try:
            mine = all_data = sched.get_retention_data()
            with self.lock_if(shared):
                # An arbiter of an older version does not give these names
                if hasattr(getattr(sched, 'conf', None), 'scheduler_names'):
                    given_back = self.gave_its_configuration_back(sched)
                    self.saved_hosts[self.path] = () if given_back else set(all_data['hosts'])
                    others = shared and self.read_last_good_file() or {'hosts': {}, 'services': {}}
                    try:
                        all_data = self.merge(all_data, others, sched.conf, given_back)
                    except Exception as exp:
                        logger.error("[PickleRetention] Cannot keep the states of the other "
                                     "schedulers: %s (%s)", exp, type(exp).__name__)
                self.write_retention_file(all_data)
        except (OSError, pickle.PicklingError, TypeError, AttributeError) as exp:
            logger.error("[PickleRetention] Retention file %s creation failed: %s",
                         self.path, exp)
            if isinstance(exp, OSError) and not getattr(sched, 'must_run', True) \
                    and not self.gave_its_configuration_back(sched):
                self.unsaved[self.path] = pickle.dumps(mine, protocol=self.protocol)
            return False
        self.savers = all_data.get('savers', {})
        logger.info("[PickleRetention] Retention file %s updated", self.path)
        return True

    # ------------------------------------------------------------------
    # Load
    # ------------------------------------------------------------------
    def hook_load_retention(self, daemon):
        """Called by the scheduler at startup to restore its state."""
        return self.load_retention_objects(daemon)

    def read_retention_file(self):
        """Return the content of ``self.path``, or raise an exception."""
        with open(self.path, 'rb') as retention_file:
            data = load_retention_bytes(retention_file.read())
        if not isinstance(data, dict) or not isinstance(data.get('hosts'), dict) \
                or not isinstance(data.get('services'), dict):
            raise ValueError("unexpected format")
        # The hosts that left their scheduler, see merge()
        for key, objects in data.pop('left', {}).items():
            data[key].update(objects)
        return data

    def read_last_good_file(self, to_load=False):
        """Like ``read_retention_file()``, with the previous file if this one is not usable.

        Return None if there is no usable file. Raise an ``OSError`` if its server is down.
        """
        asked = False
        while True:
            try:
                return self.read_retention_file()
            except FileNotFoundError:
                return None
            except Exception as exp:
                if isinstance(exp, OSError) and not asked:
                    # Maybe the server stopped a moment, and the file is good: read it again
                    asked = True
                    ask_file_system(self.path, to_load)
                elif not self.set_aside(exp):
                    return None

    def set_aside(self, exp):
        """Rename a file that cannot be used, because the next save would overwrite it.

        The previous file takes its place. Return False if there is none.
        """
        logger.error("[PickleRetention] Cannot read retention file %s: %s (%s)",
                     self.path, exp, type(exp).__name__)
        if not os.path.isfile(self.path):
            return False
        # The content is maybe good if it can not be read: a problem of permissions...
        reason = 'unreadable' if isinstance(exp, OSError) else 'corrupt'
        prefix = '%s.%s-' % (self.path, reason)
        new_path = prefix + time.strftime('%Y%m%d-%H%M%S')
        while os.path.exists(new_path):
            new_path += '.bak'
        try:
            os.rename(self.path, new_path)
            logger.error("[PickleRetention] This file is kept as %s", new_path)
            for old_path in sorted(glob.glob(glob.escape(prefix) + '*'))[:-MAX_BAD_FILES]:
                os.unlink(old_path)
            os.rename(self.path + '.bak', self.path)
        except FileNotFoundError:
            return False
        except OSError as rename_exp:
            logger.error("[PickleRetention] Cannot rename the retention files: %s", rename_exp)
            return False
        logger.warning("[PickleRetention] Loading the previous retention file")
        return True

    def forget_hosts_that_left(self, data, conf):
        """Remove the hosts that were on a scheduler with another file since this one saved them:
        maybe the acknowledgement of a problem that was solved since, and that came back.
        If no other scheduler saves in this file, this is sure at once.
        """
        others = self.other_schedulers(conf)
        left = {host for host, saver in self.savers.items()
                if saver[4] == LEFT and saver[3] not in others
                and others.isdisjoint(data.get('schedulers', ()))}
        self.take_hosts(data, left | self.out_of_date(data, conf))

    def load_retention_objects(self, sched):
        """Load the retention file into ``sched``; return True on success."""
        logger.debug("[PickleRetention] Reading retention file %s", self.path)
        if (getattr(getattr(sched, 'conf', None), 'nb_instances', 1) > 1
                and any(host.host_name not in self.saved_hosts.get(self.path, ())
                        for host in sched.hosts)):
            time.sleep(MOVE_DELAY)
        unsaved = self.unsaved.pop(self.path, None)
        try:
            with self.lock_if(self.has_other_schedulers(sched), to_load=unsaved is None):
                all_data = self.read_last_good_file(to_load=unsaved is None)
        except OSError as exp:
            logger.error("[PickleRetention] Cannot read retention file %s: %s", self.path, exp)
            all_data = None
        if all_data is None and unsaved is None:
            logger.info("[PickleRetention] No retention file %s, nothing to load", self.path)
            return False

        all_data = all_data or {'hosts': {}, 'services': {}}
        self.savers = all_data.get('savers', {})
        if self.savers:
            last = max([self.savers[host.host_name][0] for host in sched.hosts
                        if host.host_name in self.savers], default=0)
            if last > time.time():
                # The clock was ahead. We received our hosts after the scheduler that saved them
                self.received = last + 1
            self.forget_hosts_that_left(all_data, sched.conf)
        if unsaved is not None:
            logger.warning("[PickleRetention] The last save failed: the states of my hosts come "
                           "from the memory of the scheduler")
            mine = load_retention_bytes(unsaved)
            all_data = {**all_data, **mine, 'hosts': {**all_data['hosts'], **mine['hosts']},
                        'services': {**all_data['services'], **mine['services']}}
        sched.restore_retention_data(all_data)
        logger.info("[PickleRetention] Retention data loaded from %s (%d hosts, %d services)",
                    self.path, len(all_data['hosts']), len(all_data['services']))
        return True
