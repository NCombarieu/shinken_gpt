#!/usr/bin/env python
# -*- coding: utf-8 -*-
#
# Copyright (C) 2009-2017:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel-consult.de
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

import errno
import os
import time
import shlex
import sys
import subprocess
import signal

from .log import logger
from .util import string_decode, bytes_to_unicode, decode_command_output

__all__ = ('Action',)

valid_exit_status = (0, 1, 2, 3)

only_copy_prop = ('id', 'status', 'command', 't_to_go', 'timeout',
                  'env', 'module_type', 'execution_time', 'u_time', 's_time')

shellchars = ('!', '$', '^', '&', '*', '(', ')', '~', '[', ']',
              '|', '{', '}', ';', '<', '>', '?', '`')

# Bytes asked by each read on a pipe: the default capacity of a Linux pipe
READ_SIZE = 65536
# Reads done in a row on one pipe, so that a command that never stops writing
# cannot keep the worker away from its other commands
MAX_READS = 16
# Bytes kept in memory for each stream (stdout, stderr) of a command. The rest
# is read and dropped: the beginning, with the status line, is what matters.
# Raised to 4 bytes (the longest UTF-8 character) for each character of
# max_plugins_output_length when this option is very high.
MAX_KEPT_OUTPUT = 1024 * 1024
# Seconds left, once a command has exited, to the children that still have its
# output open: "exec > >(tee log)" in bash gives the last lines to a tee that
# ends some milliseconds after the command
OUTPUT_GRACE = 1
# The machine or the poller has no more descriptors, processes or memory: these errors tell
# nothing about the command
SHORTAGES = (errno.EMFILE, errno.ENFILE, errno.EAGAIN, errno.ENOMEM)


class __Action(object):
    """Common implementation for actions and checks."""
    id = 0

    @staticmethod
    def assume_at_least_id(_id):
        Action.id = max(Action.id, _id)

    def set_type_active(self):
        pass

    def set_type_passive(self):
        pass

    def get_local_environnement(self):
        local_env = os.environ.copy()
        for p in self.env:
            local_env[p] = bytes_to_unicode(self.env[p]).rstrip('\x00')
        return local_env

    def execute(self):
        self.status = 'launched'
        self.check_time = time.time()
        self._execution_start_monotonic = time.monotonic()
        self.wait_time = 0.0001
        self.last_poll = self._execution_start_monotonic
        self.output = ''
        self.long_output = ''
        self.perf_data = ''
        return self.execute__()

    def _elapsed_execution_time(self):
        start = getattr(self, '_execution_start_monotonic', None)
        if start is not None:
            return max(0.0, time.monotonic() - start)
        return max(0.0, time.time() - self.check_time)

    def abort(self, output, exit_status=3):
        """End an action that cannot be run, with the reason as output."""
        # Nothing of the process may stay on an object that will be pickled
        for prop in ('process', '_collected', '_truncated_at', '_exited_after'):
            self.__dict__.pop(prop, None)
        self.output = output
        self.exit_status = exit_status
        self.status = 'done'
        self.execution_time = self._elapsed_execution_time()

    def _start_output_collector(self):
        """Prepare the pipes of the process that was just started.

        They are read by the main loop, never by a thread, so they must not
        block.
        """
        self._collected = (bytearray(), bytearray())
        self._truncated_at = None
        # Execution time, known when the process has exited
        self._exited_after = None
        for pipe in (self.process.stdout, self.process.stderr):
            os.set_blocking(pipe.fileno(), False)

    def _collect_output(self, max_plugins_output_length):
        """Read what the command wrote so far, without waiting for more.

        Return True at the end of the output. It may never come: a background
        process started by the command can keep the pipes open for hours.
        """
        limit = max(MAX_KEPT_OUTPUT, 4 * max_plugins_output_length)
        at_the_end = True
        for pipe, data in zip((self.process.stdout, self.process.stderr), self._collected):
            for _ in range(MAX_READS):
                try:
                    chunk = os.read(pipe.fileno(), READ_SIZE)
                except BlockingIOError:
                    at_the_end = False
                    break
                if not chunk:
                    break
                room = limit - len(data)
                data += chunk[:room]
                if len(chunk) > room:
                    self._truncated_at = limit
                if len(chunk) >= READ_SIZE // 2:
                    # The pipe can be full (pages may be half used), so the
                    # command may be waiting for us: come back soon. A little
                    # later if the output is dropped: it may never stop
                    self.wait_time = 0.0001 if self._truncated_at is None else 0.002
            else:
                at_the_end = False
        return at_the_end

    def _release_process(self):
        """Close the pipes, forget the process and return its decoded output."""
        for pipe in (self.process.stdout, self.process.stderr):
            pipe.close()
        del self.process
        stdoutdata, stderrdata = [decode_command_output(data) for data in self._collected]
        del self._collected
        return stdoutdata, stderrdata

    def _set_outputs(self, out, max_plugins_output_length):
        self.get_outputs(out, max_plugins_output_length)
        if self._truncated_at is not None:
            logger.warning("The output of the action %s is too long, only its first %d bytes "
                           "were kept", self.id, self._truncated_at)
            self.long_output = ('%s\n[output truncated, only the first %d bytes were kept]'
                                % (self.long_output, self._truncated_at)).lstrip('\n')
        del self._truncated_at, self._exited_after

    def get_outputs(self, out, max_plugins_output_length):
        out = out[:max_plugins_output_length]
        out = out.replace(r'\|', '___PROTECT_PIPE___')
        elts = out.split('\n')
        elts_line1 = elts[0].split('|')
        self.output = elts_line1[0].strip().replace('___PROTECT_PIPE___', '|')
        self.perf_data = ''
        if len(elts_line1) > 1:
            self.perf_data = elts_line1[1].strip().replace('___PROTECT_PIPE___', '|')
        long_output = []
        in_perfdata = False
        for line in elts[1:]:
            if in_perfdata:
                self.perf_data += ' ' + line.strip().replace('___PROTECT_PIPE___', '|')
            else:
                line_elts = line.split('|', 1)
                long_output.append(line_elts[0].strip().replace('___PROTECT_PIPE___', '|'))
                if len(line_elts) > 1:
                    in_perfdata = True
                    self.perf_data += ' ' + line_elts[1].strip().replace('___PROTECT_PIPE___', '|')
        self.long_output = '\n'.join(long_output)
        self.output = string_decode(self.output)
        self.long_output = string_decode(self.long_output)
        self.perf_data = string_decode(self.perf_data)

    def check_finished(self, max_plugins_output_length):
        if self.status != 'launched':
            return
        self.last_poll = time.monotonic()
        _, _, child_utime, child_stime, _ = os.times()
        elapsed = self._elapsed_execution_time()
        if self._exited_after is None and self.process.poll() is not None:
            self._exited_after = self.execution_time = elapsed
            _, _, n_child_utime, n_child_stime, _ = os.times()
            self.u_time = n_child_utime - child_utime
            self.s_time = n_child_stime - child_stime
            self.wait_time = 0.0001
        self.wait_time = min(self.wait_time * 2, 0.1)
        at_the_end = self._collect_output(max_plugins_output_length)
        if self._exited_after is None:
            if elapsed > self.timeout:
                if self.kill__():
                    try:
                        self.process.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        pass
                self._collect_output(max_plugins_output_length)
                stdoutdata, stderrdata = self._release_process()
                if not stdoutdata.strip():
                    stdoutdata = stderrdata
                self._set_outputs(stdoutdata, max_plugins_output_length)
                self.status = 'timeout'
                self.execution_time = elapsed
                self.exit_status = 3
                _, _, n_child_utime, n_child_stime, _ = os.times()
                self.u_time = n_child_utime - child_utime
                self.s_time = n_child_stime - child_stime
            return
        if not at_the_end and elapsed - self._exited_after < OUTPUT_GRACE:
            return

        self.exit_status = self.process.returncode
        stdoutdata, stderrdata = self._release_process()

        if self.exit_status == -11:
            stderrdata += " signaled #11 (SIGSEGV)"
        if not stderrdata.strip() and self.exit_status not in valid_exit_status:
            stderrdata += "Abnormal termination with code: %r" % (self.exit_status,)

        if ('sh: -c: line 0: unexpected EOF while looking for matching' in stderrdata
                or ('sh: -c:' in stderrdata and ': Syntax' in stderrdata)
                or 'Syntax error: Unterminated quoted string' in stderrdata):
            stdoutdata = stdoutdata + stderrdata
            self.exit_status = 3

        if self.exit_status not in valid_exit_status:
            self.exit_status = 3
        if not stdoutdata.strip():
            stdoutdata = stderrdata

        self._set_outputs(stdoutdata, max_plugins_output_length)
        self.status = 'done'

    def copy_shell__(self, new_i):
        for prop in only_copy_prop:
            setattr(new_i, prop, getattr(self, prop))
        return new_i

    def got_shell_characters(self):
        quote = None
        escaped = False
        for char in bytes_to_unicode(self.command):
            if escaped:
                escaped = False
                continue
            if char == '\\' and quote != "'":
                escaped = True
                continue
            if quote:
                if char == quote:
                    quote = None
                elif quote == '"' and char in ('$', '`'):
                    return True
                continue
            if char in ('"', "'"):
                quote = char
                continue
            if char in shellchars:
                return True
        return False


if os.name != 'nt':
    class Action(__Action):
        def execute__(self, force_shell=False):
            force_shell |= self.got_shell_characters()
            self.command = bytes_to_unicode(self.command)
            if force_shell:
                cmd = self.command
            else:
                try:
                    cmd = shlex.split(self.command)
                except ValueError as exp:
                    self.abort('Not a valid shell command: %s' % exp)
                    return
                if not cmd:
                    self.abort('The command is empty')
                    return
            try:
                # The environment is not kept on the action: it would go back to
                # the scheduler with the result, with the secrets of the daemon
                self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                close_fds=True, shell=force_shell,
                                                env=self.get_local_environnement(),
                                                start_new_session=True)
                self._start_output_collector()
            except OSError as exp:
                if exp.errno == errno.ENOEXEC and not force_shell:
                    # A script without a shebang: a shell can run it
                    return self.execute__(True)
                if exp.errno in SHORTAGES:
                    logger.debug("Cannot launch the command of the action %s now: %s",
                                 self.id, exp)
                    self.abort(str(exp))
                    return 'shortage'
                # The error gives the name of the program. The arguments can be
                # passwords: not for everybody who reads the logs
                logger.error("Fail launching the command of the action %s: %s", self.id, exp)
                logger.debug("The command of the action %s is: %s", self.id, self.command)
                # Not launched is a problem, but 2 means "in maintenance" for a maintenance
                # check: nobody would be notified any more
                is_maintenance = getattr(self, 'check_variant', 'state') == 'maintenance'
                self.abort(str(exp), exit_status=3 if is_maintenance else 2)
            except ValueError as exp:
                # NUL byte or lone surrogate in the command or its environment
                logger.error("Fail launching the command of the action %s: %s", self.id, exp)
                self.abort('Not a valid command: %s' % exp)

        def kill__(self):
            """Kill the process group. Return False if we have no right to do it."""
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError as exp:
                # The command switched to another user (sudo, setuid plugin)
                logger.warning("Cannot kill the command of the action %s after its timeout, "
                               "it runs as another user: %s", self.id, exp)
                return False
            return True
else:
    import ctypes
    TerminateProcess = ctypes.windll.kernel32.TerminateProcess

    class Action(__Action):
        def execute__(self):
            self.command = bytes_to_unicode(self.command)
            try:
                cmd = shlex.split(self.command)
            except ValueError as exp:
                self.abort('Not a valid shell command: %s' % exp)
                return
            try:
                self.process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                env=self.get_local_environnement(), shell=True)
                self._start_output_collector()
            except OSError as exp:
                logger.info("Fail launching the command of the action %s: %s", self.id, exp)
                self.status = 'timeout'
                self.execution_time = self._elapsed_execution_time()

        def kill__(self):
            TerminateProcess(int(self.process._handle), -1)
            return True
