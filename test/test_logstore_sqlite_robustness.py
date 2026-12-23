#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The history of Livestatus survives strange lines and damaged databases."""

import os
import sqlite3
import threading
import time
import unittest
from unittest import mock

import livestatus_testlib as lib

from shinken.modulesmanager import ModulesManager


class LogStoreTest(lib.LivestatusTest):

    def make_store_broker(self, **options):
        """A broker and its opened sqlite log store."""
        options.setdefault('max_logs_age', '0')
        store = lib.sqlite_store(self.tmpdir, **options)
        broker = self.make_broker(store=store)
        store.load(broker)
        store.open()
        store.prepare_log_db_table()
        self.addCleanup(store.close)
        return broker, store

    def store_line(self, store, text):
        """Store one monitoring log line, dated from now."""
        store.manage_log_brok(lib.log_brok('[%d] %s' % (time.time(), text)))
        store.commit()

    def rows(self, broker, columns, filters=''):
        """The rows of the log table, oldest first."""
        answer = self.ask(broker, 'GET log\nColumns: lineno %s\n%s\n' % (columns, filters))
        rows = [row.split(';') for row in answer.splitlines()]
        return [row[1:] for row in sorted(rows, key=lambda row: int(row[0]))]


class TestLines(LogStoreTest):

    def test_text_which_cannot_be_encoded(self):
        broker, store = self.make_store_broker()
        self.store_line(store, 'HOST ALERT: test_host_0;DOWN;HARD;1;d\udce9faut')
        self.store_line(store, 'HOST ALERT: test_host_0;UP;HARD;1;d\xe9faut')
        self.assertEqual([['d?faut'], ['d\xe9faut']], self.rows(broker, 'plugin_output'))

    def test_error_in_a_submodule(self):
        """A sub-module which fails once gets the next lines."""
        broker = self.make_broker()
        received = []

        class Store(lib.livestatus_mod.BuiltinNullLogStore):
            def manage_log_brok(self, brok):
                received.append(brok.data['log'])
                if len(received) == 1:
                    raise RuntimeError('only once')

        store = Store()
        broker.db = store
        broker.modules_manager = ModulesManager('livestatus', self.tmpdir, [])
        broker.modules_manager.instances = [store]
        thread = threading.Thread(target=broker.main_thread_run, daemon=True)
        thread.start()
        try:
            broker.to_q.put([lib.log_brok('[1] first')])
            self.assertTrue(lib.wait_until(lambda: broker.modules_manager.to_restart))
            self.assertTrue(lib.wait_until(lambda: not broker.modules_manager.to_restart))
            broker.to_q.put([lib.log_brok('[1] second')])
            self.assertTrue(lib.wait_until(lambda: len(received) == 2))
        finally:
            broker.interrupted = True
            thread.join(15)
        self.assertFalse(thread.is_alive())


class TestDamagedDatabase(LogStoreTest):

    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.tmpdir, 'livestatus.db')

    def set_aside(self):
        return sorted(name for name in os.listdir(self.tmpdir) if '.corrupt-' in name)

    def write(self, name, content):
        with open(os.path.join(self.tmpdir, name), 'wb') as handle:
            handle.write(content)

    def read(self, name):
        with open(os.path.join(self.tmpdir, name), 'rb') as handle:
            return handle.read()

    def assert_works(self, broker, store):
        self.store_line(store, 'HOST ALERT: test_host_0;DOWN;HARD;1;new')
        self.assertEqual([['new']], self.rows(broker, 'plugin_output'))

    def test_not_a_database(self):
        garbage = b'precious but strange content ' * 100
        self.write('livestatus.db', garbage)
        self.write('livestatus.db-wal', b'wal')
        with self.assertLogs('Shinken', 'ERROR') as logs:
            broker, store = self.make_store_broker()
        name = self.set_aside()[0]
        self.assertEqual((garbage, b'wal'), (self.read(name), self.read(name + '-wal')))
        self.assertIn('%s .recover' % name, logs.output[0])
        self.assert_works(broker, store)

    def test_malformed_schema(self):
        _, store = self.make_store_broker(journal_mode='delete')
        store.close()
        content = self.read('livestatus.db')
        page_size = int.from_bytes(content[16:18], 'big')
        damaged = content[:100] + b'\xff' * (page_size - 100) + content[page_size:]
        self.write('livestatus.db', damaged)
        broker, store = self.make_store_broker()
        name, = self.set_aside()
        self.assertEqual(damaged, self.read(name))
        self.assert_works(broker, store)

    def test_read_only(self):
        self.write('livestatus.db', b'garbage' * 1000)
        self.make_store_broker(read_only='1')
        self.assertEqual([], self.set_aside())

    def test_other_errors(self):
        """A sound database which cannot be used now stays where it is."""
        _, store = self.make_store_broker(journal_mode='delete')
        store.close()
        connect = sqlite3.connect

        def connect_without_waiting(*args, **kwargs):
            kwargs['timeout'] = 0
            return connect(*args, **kwargs)

        other = connect(self.path, isolation_level=None)
        self.addCleanup(other.close)
        other.execute('BEGIN EXCLUSIVE')
        store = lib.sqlite_store(self.tmpdir)
        with mock.patch('sqlite3.connect', connect_without_waiting):
            store.open()
            self.addCleanup(store.close)
            with self.assertRaisesRegex(Exception, 'locked'):
                store.prepare_log_db_table()
        self.assertEqual([], self.set_aside())

    def test_only_one_attempt(self):
        self.write('livestatus.db', b'garbage' * 1000)
        store = lib.sqlite_store(self.tmpdir)
        store.open()
        self.addCleanup(store.close)
        reopen = store.open

        def fail_again():
            self.write('livestatus.db', b'garbage' * 1000)
            reopen()

        with mock.patch.object(store, 'open', fail_again), \
                self.assertRaisesRegex(Exception, 'not a database'):
            store.prepare_log_db_table()
        self.assertEqual(1, len(self.set_aside()))


if __name__ == '__main__':
    unittest.main()
