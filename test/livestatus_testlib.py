# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Helpers of the Livestatus protocol tests: a broker module fed by a real
scheduler, and client threads reached through real sockets."""

import os
import queue
import shutil
import socket
import sys
import tempfile
import time

from shinken_test import ShinkenTest, time_hacker

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES_DIR = os.path.join(REPO, 'modules')
if MODULES_DIR not in sys.path:
    sys.path.append(MODULES_DIR)

from shinken.brok import Brok  # noqa: E402
from shinken.misc.datamanager import datamgr  # noqa: E402
from shinken.objects.module import Module  # noqa: E402

import livestatus.module as livestatus_mod  # noqa: E402
import logstore_sqlite.module as logstore_sqlite  # noqa: E402
from livestatus.livestatus_client_thread import LiveStatusClientThread  # noqa: E402
from livestatus.livestatus_obj import LiveStatus  # noqa: E402
from livestatus.livestatus_query_cache import LiveStatusQueryCache  # noqa: E402

CLIENT_ADDRESS = ('192.0.2.7', 41234)


def livestatus_conf(**options):
    """Configuration of a livestatus module which listens nowhere by default."""
    params = {'module_name': 'livestatus', 'module_type': 'livestatus'}
    params.update(options)
    conf = Module(params)
    conf.properties = livestatus_mod.properties.copy()
    conf.modules = []
    return conf


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def sqlite_store(directory, **options):
    """A log store in ``directory``, not opened."""
    params = {'module_name': 'logstore-sqlite', 'module_type': 'logstore_sqlite',
              'database_file': os.path.join(directory, 'livestatus.db')}
    params.update(options)
    conf = Module(params)
    conf.properties = logstore_sqlite.properties.copy()
    return logstore_sqlite.get_instance(conf)


def log_brok(line):
    """The brok of one monitoring log line."""
    brok = Brok('log', {'log': line + '\n'})
    brok.prepare()
    return brok


def wait_until(condition, timeout=10):
    """Tell whether ``condition()`` becomes true before ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


def read_all(sock, timeout=10):
    """Read until the end of file; fail with a timeout error otherwise."""
    sock.settimeout(timeout)
    chunks = []
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            return b''.join(chunks)
        chunks.append(chunk)


def read_exactly(sock, size, timeout=10):
    sock.settimeout(timeout)
    data = b''
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError('got %r, %d bytes expected' % (data, size))
        data += chunk
    return data


def read_fixed16(sock, timeout=10):
    """Read one ``ResponseHeader: fixed16`` answer: ``(status code, body)``."""
    header = read_exactly(sock, 16, timeout)
    assert header[15:] == b'\n', header
    return int(header[:3]), read_exactly(sock, int(header[4:15]), timeout)


class LivestatusTest(ShinkenTest):
    """Two hosts (test_host_0, test_router_0) and one service (test_ok_0)
    behind a Livestatus module."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.setup_with_file('etc/shinken_1r_1h_1s.cfg')
        time_hacker.set_real_time()
        self.clients = []

    def tearDown(self):
        for thread, sock in self.clients:
            thread.request_stop()
            sock.close()
        for thread, _ in self.clients:
            if thread.ident is not None:
                thread.join(10)
                self.assertFalse(thread.is_alive())
        time_hacker.set_my_time()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def make_broker(self, store=None, **options):
        """A Livestatus module instance which knows the scheduler objects."""
        broker = livestatus_mod.get_instance(livestatus_conf(**options))
        broker.from_q = queue.Queue()
        broker.to_q = queue.Queue()
        broker.db = store or livestatus_mod.BuiltinNullLogStore()
        broker.datamgr = datamgr
        datamgr.load(broker.rg)
        broker.query_cache = LiveStatusQueryCache()
        broker.query_cache.disable()
        broker.rg.register_cache(broker.query_cache)
        broker.rg.load_external_queue(broker.from_q)
        broker.livestatus = LiveStatus(broker.datamgr, broker.query_cache, broker.db,
                                       broker.pnp_path, broker.from_q)
        self.feed(broker)
        return broker

    def feed(self, broker):
        """Send every object of the scheduler to the module."""
        self.sched.brokers['Default-Broker'] = {'broks': [], 'has_full_broks': False}
        self.sched.fill_initial_broks('Default-Broker')
        for brok in self.sched.brokers['Default-Broker']['broks']:
            brok.prepare()
            broker.rg.manage_brok(brok)
        self.sched.brokers['Default-Broker']['broks'] = []

    def connect(self, broker, address=CLIENT_ADDRESS, start=True):
        """Start a client thread; return it with the client side socket."""
        server_side, client_side = socket.socketpair()
        thread = LiveStatusClientThread(server_side, address, broker)
        thread.daemon = True
        self.clients.append((thread, client_side))
        if start:
            thread.start()
        return thread, client_side

    def ask(self, broker, request, timeout=10):
        """Send a request, close the sending side, return the whole answer."""
        _, sock = self.connect(broker)
        sock.sendall(request if isinstance(request, bytes) else request.encode('utf-8'))
        sock.shutdown(socket.SHUT_WR)
        return read_all(sock, timeout).decode('utf-8')


def drain(que):
    """Every element waiting in a queue."""
    items = []
    while True:
        try:
            items.append(que.get_nowait())
        except queue.Empty:
            return items
