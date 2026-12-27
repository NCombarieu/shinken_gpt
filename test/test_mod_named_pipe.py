#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Tests of the named-pipe (nagios.cmd) module."""

import os
import queue
import select
import shutil
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES_DIR = os.path.join(REPO, 'modules')
if REPO not in sys.path:
    sys.path.insert(0, REPO)
if MODULES_DIR not in sys.path:
    sys.path.append(MODULES_DIR)

from shinken.external_command import ExternalCommand  # noqa: E402
from shinken.modulesmanager import ModulesManager  # noqa: E402
from shinken.objects.config import Config  # noqa: E402
from shinken.objects.module import Module  # noqa: E402

import named_pipe.module as pipe_mod  # noqa: E402


def real_time():
    """The legacy test helpers (shinken_test.TimeHacker) fake time.time()
    and time.sleep() process-wide; external processes need the real clock.
    Switch every loaded hacker to real time and return them."""
    hackers = []
    # Restore in reverse import order: a later hacker saved the fake clock
    # of an earlier one as its "original".
    for name, module in reversed(list(sys.modules.items())):
        hacker = getattr(module, 'time_hacker', None) if name.endswith('shinken_test') else None
        if hacker is not None and hacker not in hackers:
            hacker.set_real_time()
            hackers.append(hacker)
    return hackers


def make_module(path):
    modconf = Module({'module_name': 'named-pipe', 'module_type': 'named_pipe',
                      'command_file': path})
    modconf.properties = pipe_mod.properties.copy()
    return pipe_mod.get_instance(modconf)


class TestCommandBuffer(unittest.TestCase):

    def test_split_fragments_and_decode(self):
        buf = pipe_mod.CommandBuffer()
        self.assertEqual([], buf.feed(b'[1] DISABLE_NOTIF'))
        self.assertEqual(['[1] DISABLE_NOTIFICATIONS', '[2] ACK;h\xf4te'],
                         buf.feed(b'ICATIONS\n\n[2] ACK;h\xc3\xb4te\r\n[3] ADD'))
        self.assertEqual(['[3] ADD_SVC_COMMENT;h;s;1;admin;r\xe9seau'],
                         buf.feed(b'_SVC_COMMENT;h;s;1;admin;r\xe9seau\n'))
        self.assertEqual(b'', buf.pending)

    def test_endless_line_is_dropped(self):
        buf = pipe_mod.CommandBuffer()
        buf.feed(b'x' * (pipe_mod.MAX_LINE_LENGTH + 1))
        self.assertEqual(b'', buf.pending)

    def test_line_without_its_end(self):
        """printf '[%s] COMMAND' > nagios.cmd"""
        buf = pipe_mod.CommandBuffer()
        with mock.patch.object(pipe_mod.time, 'monotonic') as now:
            now.return_value = 100
            self.assertEqual([], buf.flush())
            buf.feed(b'[1] ENABLE_')
            now.return_value = 101
            self.assertEqual([], buf.flush())
            buf.feed(b'NOTIFICATIONS')
            now.return_value = 102.5
            self.assertEqual([], buf.flush())
            now.return_value = 103
            self.assertEqual(['[1] ENABLE_NOTIFICATIONS'], buf.flush())
            self.assertEqual([], buf.flush())
            # The next writer has a good line
            buf.feed(b'garbage')
            now.return_value = 106
            self.assertEqual([], buf.flush())
            self.assertEqual(['[2] X'], buf.feed(b'[2] X\n'))


class TestNamedPipe(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, 'rw', 'nagios.cmd')
        self.module = make_module(self.path)
        self.module.from_q = queue.Queue()

    def tearDown(self):
        self.module.do_stop()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def write(self, data):
        fd = os.open(self.path, os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)

    def received(self):
        commands = []
        while not self.module.from_q.empty():
            commands.append(self.module.from_q.get())
        return commands

    def test_fifo_creation(self):
        self.assertIsNotNone(self.module.open())
        mode = os.stat(self.path).st_mode
        self.assertTrue(stat.S_ISFIFO(mode))
        self.assertEqual(0o660, stat.S_IMODE(mode))

    def test_replaces_a_regular_file(self):
        os.makedirs(os.path.dirname(self.path))
        open(self.path, 'w').close()
        self.module.open()
        self.assertTrue(stat.S_ISFIFO(os.stat(self.path).st_mode))

    def test_commands_are_queued(self):
        self.module.open()
        self.assertEqual(0, self.module.do_loop_turn(timeout=0))
        self.write(b'[1700000000] DISABLE_NOTIFICATIONS\n'
                   b'[1700000000] ADD_HOST_COMMENT;h1;1;admin;\xc3\xa9t\xc3\xa9\n[17000')
        self.assertEqual(2, self.module.do_loop_turn(timeout=1))
        # the writer closed the pipe: the next writer is still read
        self.write(b'00000] ENABLE_NOTIFICATIONS\n')
        self.assertEqual(1, self.module.do_loop_turn(timeout=1))
        commands = self.received()
        self.assertTrue(all(isinstance(c, ExternalCommand) for c in commands))
        self.assertEqual(['[1700000000] DISABLE_NOTIFICATIONS',
                          '[1700000000] ADD_HOST_COMMENT;h1;1;admin;été',
                          '[1700000000] ENABLE_NOTIFICATIONS'],
                         [c.cmd_line for c in commands])

    def test_more_than_one_read(self):
        """A read that is full stops anywhere in a command."""
        self.module.open()
        lines = ['[1] ADD_HOST_COMMENT;h1;1;admin;' + 'é' * 200, '[2] ENABLE_NOTIFICATIONS',
                 '[3] DISABLE_NOTIFICATIONS']
        for size in (64, 65, 66):
            with mock.patch.object(pipe_mod, 'READ_SIZE', size):
                self.write(''.join(line + '\n' for line in lines).encode('utf-8'))
                self.assertEqual(3, self.module.do_loop_turn(timeout=1))
            self.assertEqual(lines, [c.cmd_line for c in self.received()])

    def test_command_without_newline(self):
        self.module.open()
        self.write(b'[1] ENABLE_NOTIFICATIONS')
        self.assertEqual(0, self.module.do_loop_turn(timeout=1))
        self.assertEqual(0, self.module.do_loop_turn(timeout=0))
        with mock.patch.object(pipe_mod, 'LINE_TIMEOUT', 0):
            self.assertEqual(1, self.module.do_loop_turn(timeout=0))
        self.assertEqual(['[1] ENABLE_NOTIFICATIONS'], [c.cmd_line for c in self.received()])

    def turn_after(self, seconds):
        with mock.patch.object(pipe_mod.time, 'monotonic') as now:
            now.return_value = self.module.buffer.last_data + seconds
            self.module.do_loop_turn(timeout=0)
        return [c.cmd_line for c in self.received()]

    def test_slow_writer(self):
        """(printf '[1] PROCESS_X;a'; sleep 3; echo ';b') > nagios.cmd"""
        self.module.open()
        fd = os.open(self.path, os.O_WRONLY)
        os.write(fd, b'[1] PROCESS_X;a')
        self.assertEqual([], self.turn_after(0))
        self.assertEqual([], self.turn_after(3))
        self.assertEqual([], self.turn_after(20))
        os.write(fd, b';b\n[2] PROCESS_X;c')
        self.assertEqual(['[1] PROCESS_X;a;b'], self.turn_after(0))
        os.close(fd)
        self.assertEqual([], self.turn_after(1))
        self.assertEqual(['[2] PROCESS_X;c'], self.turn_after(3))
        # Our own writer end is back: no end of file, that would make a busy loop
        self.assertEqual([], select.select([self.module.fifo], [], [], 0)[0])

    def test_writer_that_never_ends_its_line(self):
        self.module.open()
        fd = os.open(self.path, os.O_WRONLY)
        self.addCleanup(os.close, fd)
        os.write(fd, b'[1] PROCESS_X;a')
        self.assertEqual([], self.turn_after(0))
        self.assertEqual([], self.turn_after(29))
        self.assertEqual(['[1] PROCESS_X;a'], self.turn_after(30))

    def test_fifo_replaced_during_a_line(self):
        for replace in (lambda: None, lambda: os.mkfifo(self.path)):
            self.module.open()
            self.write(b'[1] PROCESS_X;a')
            self.assertEqual([], self.turn_after(0))
            os.unlink(self.path)
            replace()
            self.assertEqual(['[1] PROCESS_X;a'], self.turn_after(3))
            self.write(b'[2] NEW\n')
            self.assertEqual(['[2] NEW'], self.turn_after(0))

    def test_removed_fifo(self):
        """A script, or a cleanup, removes the FIFO: it is created again."""
        self.module.open()
        self.write(b'[1] LAST\n[1] HALF')
        os.unlink(self.path)
        self.assertEqual(1, self.module.do_loop_turn(timeout=1))
        self.write(b'[1] NEW\n')
        self.assertEqual(1, self.module.do_loop_turn(timeout=1))
        self.assertEqual(['[1] LAST', '[1] NEW'], [c.cmd_line for c in self.received()])

    def test_replaced_fifo(self):
        """Another program created its own FIFO: a writer may already wait in open()."""
        self.module.open()
        os.unlink(self.path)
        os.mkfifo(self.path)
        inode = os.stat(self.path).st_ino
        self.assertEqual(0, self.module.do_loop_turn(timeout=0))
        self.assertEqual(inode, os.stat(self.path).st_ino)
        self.write(b'[1] NEW\n')
        self.assertEqual(1, self.module.do_loop_turn(timeout=1))

    def test_fifo_replaced_by_a_file(self):
        """echo > nagios.cmd, just after the FIFO was removed."""
        self.module.open()
        os.unlink(self.path)
        with open(self.path, 'w') as handle:
            handle.write('[1] FIRST\n\n[2] SECOND')
        self.assertEqual(2, self.module.do_loop_turn(timeout=0))
        self.assertEqual(['[1] FIRST', '[2] SECOND'], [c.cmd_line for c in self.received()])
        self.assertTrue(stat.S_ISFIFO(os.stat(self.path).st_mode))

    def test_fifo_replaced_by_something_else(self):
        self.module.open()
        os.unlink(self.path)
        os.symlink('/etc/passwd', self.path)
        self.assertEqual(0, self.module.do_loop_turn(timeout=0))
        self.assertTrue(stat.S_ISFIFO(os.lstat(self.path).st_mode))
        os.unlink(self.path)
        os.mkdir(self.path)
        self.assertEqual(0, self.module.do_loop_turn(timeout=0))
        # No crash: main() tries again later
        self.assertIsNone(self.module.fifo)
        os.rmdir(self.path)
        self.module.do_loop_turn(timeout=0)
        self.write(b'[1] NEW\n')
        self.assertEqual(1, self.module.do_loop_turn(timeout=1))

    def test_stop_after_the_new_process(self):
        """The arbiter starts a new process: the old one must not remove its FIFO."""
        self.module.open()
        new = make_module(self.path)
        new.open()
        self.module.do_stop()
        self.assertTrue(os.path.exists(self.path))
        new.do_stop()
        self.assertFalse(os.path.exists(self.path))

    def test_stop_removes_the_fifo(self):
        """What was already in the pipe is not lost: its writer saw no error."""
        self.module.open()
        self.write(b'[1] LAST\n')
        self.module.do_stop()
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual('[1] LAST', self.module.from_q.get_nowait().cmd_line)

    def test_stop_just_after_a_line_without_newline(self):
        for (writes_more, expected) in ((False, ['[1] LAST', '[2] PRINTF;x']),
                                        (True, ['[1] LAST'])):
            self.module.open()
            self.module.buffer = pipe_mod.CommandBuffer()
            self.write(b'[1] LAST\n[2] PRINTF;x')
            fd = os.open(self.path, os.O_WRONLY) if writes_more else None
            self.module.do_stop()
            if writes_more:
                self.assertRaises(BrokenPipeError, os.write, fd, b'yz\n')
                os.close(fd)
            self.assertEqual(expected, [c.cmd_line for c in self.received()])

    def test_stop_while_a_script_goes_on_writing(self):
        """The beginning of a line was run: a command for web12 went to web1."""
        self.module.open()
        fd = os.open(self.path, os.O_WRONLY)
        self.addCleanup(os.close, fd)
        os.write(fd, b'[1] FIRST\n[2] DISABLE_HOST_CHECK;web')
        blocks = [b'1', b'2\n[3] DISABLE_HOST_CHECK;web1']
        read = os.read
        received = []

        def read_then_write(*args):
            data = read(*args)
            if blocks:
                os.write(fd, blocks.pop(0))
            return data

        def put(command):
            # Or this line would be lost without any error for the script
            self.assertRaises(BrokenPipeError, os.write, fd, b'[4] TOO_LATE\n')
            received.append(command.cmd_line)
        self.module.from_q = mock.Mock(put=put)
        with mock.patch('os.read', read_then_write):
            self.module.do_stop()
        self.assertEqual(['[1] FIRST', '[2] DISABLE_HOST_CHECK;web12'], received)

    def test_stop_with_a_script_that_never_ends(self):
        self.module.open()
        fd = os.open(self.path, os.O_WRONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, fd)
        block, read = b'[1] X\n' * 5000, os.read

        def write_then_read(*args):
            os.write(fd, block)
            return read(*args)
        with mock.patch('os.read', write_then_read):
            self.module.do_stop()
        self.assertGreater(len(self.received()), 5000)


class TestNamedPipeProcess(unittest.TestCase):
    """Run the module as an external process, like the arbiter does."""

    def setUp(self):
        self.time_hackers = real_time()
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        for hacker in reversed(self.time_hackers):
            hacker.set_my_time()

    def test_external_process(self):
        path = os.path.join(self.tmpdir, 'nagios.cmd')
        module = make_module(path)
        module.create_queues()
        module.start()
        try:
            deadline = time.monotonic() + 20
            while not os.path.exists(path):
                self.assertLess(time.monotonic(), deadline, 'FIFO not created')
                time.sleep(0.1)
            with open(path, 'w') as pipe:
                pipe.write('[1700000000] SCHEDULE_FORCED_HOST_CHECK;h1;1700000000\n')
            command = module.from_q.get(timeout=10)
            self.assertEqual('[1700000000] SCHEDULE_FORCED_HOST_CHECK;h1;1700000000',
                             command.cmd_line)
        finally:
            module.stop_process()


class TestCommandFileDirective(unittest.TestCase):
    """command_file in shinken.cfg instantiates the module on the arbiter."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_autogenerated_module(self):
        cfg = os.path.join(self.tmpdir, 'shinken.cfg')
        with open(cfg, 'w') as handle:
            handle.write('command_file=%s/nagios.cmd\n'
                         'define arbiter {\n arbiter_name arbiter-master\n'
                         ' address localhost\n port 7770\n}\n' % self.tmpdir)
        conf = Config()
        raw_objects = conf.read_config_buf(conf.read_config([cfg]))
        conf.create_objects_for_type(raw_objects, 'arbiter')
        conf.create_objects_for_type(raw_objects, 'module')
        conf.early_arbiter_linking()
        arbiter = list(conf.arbiters)[0]
        self.assertEqual(['named_pipe'], [m.module_type for m in arbiter.modules])

        manager = ModulesManager('arbiter', MODULES_DIR, [])
        manager.set_modules(arbiter.modules)
        manager.load_and_init()
        self.assertEqual(1, len(manager.instances))
        self.assertIsInstance(manager.instances[0], pipe_mod.NamedPipe)
        self.assertEqual(os.path.join(self.tmpdir, 'nagios.cmd'), manager.instances[0].pipe_path)


if __name__ == '__main__':
    unittest.main()
