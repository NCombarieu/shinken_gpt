# -*- coding: utf-8 -*-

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

"""Cheroot, for a port that anybody can reach.

It relies on details of Cheroot that are not documented: run test_http_strangers.py before
you accept a new version of it in pyproject.toml.

Cheroot gives a thread to each connection, and the thread waits for what the client sends.
A daemon has 16 of them: 16 clients that send nothing, or a byte from time to time, stop all
its exchanges. Cheroot also loads in memory whatever they send. Here a client that has not
shown the shared secret cannot make a thread wait, nor fill the memory:

- the TLS handshake and the head of the request (first line and headers) are taken as they
  come. In the meantime the connection is in the selector of Cheroot, without a thread;
- the head has a maximum size, and so has the number of the strangers that wait;
- only the code that checked the secret reads the body. When nobody read it, the answer is
  sent, the connection closed, and what still comes is dropped;
- a connection gets a second request only if the first one was trusted, and the answers to
  the others are short: they always find room in the network buffers.
"""

import contextlib
import logging
import operator
import re
import socket
import ssl
import time
from traceback import format_exc

from cheroot.errors import FatalSSLAlert
from cheroot.makefile import StreamReader, StreamWriter
from cheroot.server import HTTPConnection, HTTPRequest
from cheroot.ssl.builtin import BuiltinSSLAdapter
from cheroot.wsgi import Gateway_10
from cheroot.wsgi import Server as CherootWSGIServer

from shinken.log import logger
from shinken.misc.common import RateLimiter

# First line and headers of a request. Ours have some hundred bytes
MAX_HEAD_SIZE = 65536

# Connections that wait for a client that has not shown the shared secret. Above, the oldest
# ones are closed: our clients send their request at once
MAX_WAITING_CONNECTIONS = 200

# Key of the WSGI environment: function to call when the client is one of ours
TRUST_CLIENT = 'shinken.trust_client'

# Cheroot refuses the lines that do not end with CRLF, but only when it reads them
_END_OF_HEAD = re.compile(rb'\n\r?\n')

# Cheroot reads a line by pieces of this size, and looks at the maximum after each one
_LINE_PIECE = 256

# What a socket raises when the client has not sent enough yet
_NOT_YET = (BlockingIOError, ssl.SSLWantReadError, ssl.SSLWantWriteError)


class RequestReader(StreamReader):
    """Buffer of a connection, filled without waiting until it holds the head of a request."""

    def add(self, data):
        self._read_buf = self._read_buf[self._read_pos:] + data
        self._read_pos = 0

    def clear(self):
        self._read_buf = b''
        self._read_pos = 0

    def has_data(self):
        """Tell Cheroot whether there is a request to process: a part of one is not enough."""
        return (len(self._read_buf) - self._read_pos >= MAX_HEAD_SIZE + _LINE_PIECE
                or _END_OF_HEAD.search(self._read_buf, self._read_pos) is not None)


def make_file(sock, mode, bufsize):
    return (RequestReader if 'r' in mode else StreamWriter)(sock, mode, bufsize)


class Request(HTTPRequest):
    trusted = False

    def read_request_line(self):
        try:
            return super().read_request_line()
        except ValueError:
            # Cheroot would write a traceback for each of them
            self.simple_response('400 Bad Request', 'Malformed Request-URI')
            return False

    def read_request_headers(self):
        if not super().read_request_headers():
            return False
        # Cheroot would read without any limit a body in chunks, or with a negative size
        if self.chunked_read:
            self.simple_response('411 Length Required', 'The size of the body is needed')
        elif not self.inheaders.get(b'Content-Length', b'0').isdigit():
            self.simple_response('400 Bad Request', 'Malformed Content-Length')
        else:
            return True
        return False

    def send_headers(self):
        # To keep the connection, Cheroot would load the rest of the body in memory
        if not self.trusted or self.rfile.remaining:
            self.close_connection = True
        super().send_headers()


class Gateway(Gateway_10):
    def get_environ(self):
        environ = super().get_environ()
        environ[TRUST_CLIENT] = self.trust_client
        return environ

    def trust_client(self):
        self.req.trusted = self.req.conn.trusted = True


class Connection(HTTPConnection):
    """A connection that has a thread only to do something, not to wait for a stranger.

    Cheroot calls communicate() from a thread each time that the client has sent something. The
    connection goes back to the selector if it returns True, else it is closed.
    """

    RequestHandlerClass = Request

    def __init__(self, server, sock, _makefile=None):
        super().__init__(server, sock, make_file)
        self.need_handshake = server.ssl_adapter is not None
        self.answered = False
        # Its client has shown the secret at least once
        self.trusted = False
        # Closed by Server.make_room()
        self.ended = False
        # When to give up on the head of the current request, then on the end of the connection
        self.deadline = None

    def communicate(self):
        if self.ended:
            # A request can have come just before: its answer would be lost, and the daemons
            # give their results and their broks only once
            return False
        if self.server.ssl_adapter is not None:
            # OpenSSL puts its errors in a queue of the thread. CPython does not always empty
            # it after a lost connection: the next one served by this thread would then take
            # the old error for its own. The creation of an SSL object empties the queue.
            self.server.ssl_adapter.context.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(),
                                                     server_side=True)
        if self.deadline is None:
            self.deadline = time.monotonic() + self.server.timeout
        try:
            self.socket.settimeout(0)
            if not self.answered:
                self.receive_head()
                self.socket.settimeout(self.server.timeout)
                if super().communicate():
                    self.deadline = None
                    return True
                self.end_of_answer()
            return self.drop_input()
        except _NOT_YET:
            return time.monotonic() < self.deadline
        except (ssl.SSLEOFError, ssl.SSLZeroReturnError):
            # It has left, like a port scanner or a TCP probe. Python 3.11.2 (Debian 12) raises
            # the second error for both ways to leave: with a TLS goodbye, or without
            pass
        except ssl.SSLError as exp:
            self.server.log_refused_handshake(self.remote_addr, exp.reason)
        except OSError:
            pass
        return False

    def receive_head(self):
        """Take what the client has sent, up to the end of the head.

        :raise OSError: one of _NOT_YET if the rest has to come, another one if it never will
        """
        if self.need_handshake:
            self.socket.do_handshake()
            self.need_handshake = False
        while not self.rfile.has_data():
            # At least a TLS record: the selector does not see what OpenSSL would keep
            data = self.socket.recv(16384)
            if not data:
                raise ConnectionAbortedError('closed by the client')
            self.rfile.add(data)

    def end_of_answer(self):
        """Say that nothing more will be sent.

        The connection is not closed yet: if there was unread data, or if more came, it would be
        reset, and the client could lose the answer.
        """
        self.answered = True
        # What was already received is dropped too. If it held the head of another request,
        # Cheroot would give the connection to a thread again and again, without any pause
        self.rfile.clear()
        self.deadline = time.monotonic() + self.server.timeout
        self.socket.settimeout(0)
        self.socket.shutdown(socket.SHUT_WR)

    def close(self):
        super().close()
        # The destructor would try to send what is left, and write a traceback on stderr
        with contextlib.suppress(OSError):
            self.wfile.close()

    def drop_input(self):
        """Drop what the client still sends. Return False when it has closed the connection."""
        # A thread does not spend its time on a fast client either: 1 MB each time
        for _ in range(16):
            if not self.socket.recv(65536):
                return False
        return time.monotonic() < self.deadline


class LazySSLAdapter(BuiltinSSLAdapter):
    """TLS whose handshake is left to the threads.

    Cheroot does it in the only thread that accepts the connections: one client that connected
    and sent nothing blocked everybody for 10 seconds.
    """

    def wrap(self, sock):
        try:
            sock = self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        except OSError as exp:
            # The client has already left
            raise FatalSSLAlert(*exp.args) from exp
        return sock, {'wsgi.url_scheme': 'https', 'HTTPS': 'on'}


class Server(CherootWSGIServer):
    ConnectionClass = Connection
    max_request_header_size = MAX_HEAD_SIZE
    # Cheroot would count the strangers that wait, and close the connections of our clients
    # after each request: MAX_WAITING_CONNECTIONS limits them all
    keep_alive_conn_limit = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.gateway = Gateway
        self.refused_handshakes = RateLimiter()
        self.errors = RateLimiter()

    def process_conn(self, conn):
        """Give a connection to a thread, once the client has sent something."""
        if conn.last_used is None:
            # It was just accepted
            self.make_room()
            self.put_conn(conn)
        else:
            super().process_conn(conn)

    def make_room(self):
        """End the connection that waits for the longest time, if there are too many.

        Not the ones of our clients: they keep them between two requests, and Cheroot closes
        them after ``timeout`` seconds without any.
        """
        waiting = [conn for _, conn in self._connections._selector.connections
                   if conn is not self and not conn.ended and not conn.trusted]
        if len(waiting) >= MAX_WAITING_CONNECTIONS:
            oldest = min(waiting, key=operator.attrgetter('last_used'))
            oldest.ended = True
            with contextlib.suppress(OSError):
                # The selector sees it, and a thread closes it as if the client had left.
                # Without the method of SSLSocket, which would forget the TLS connection.
                socket.socket.shutdown(oldest.socket, socket.SHUT_RDWR)

    def error_log(self, msg='', level=logging.INFO, traceback=False):
        """Write in the log of the daemon what Cheroot would write on stderr.

        Below a warning, it is only a client that left, like a TCP probe: any number of them can
        come.
        """
        if level < logging.WARNING:
            logger.debug("HTTP server: %s", msg)
        elif self.errors.allows(msg):
            logger.log(level, "HTTP server: %s%s", msg,
                       '\n' + format_exc() if traceback else '')

    def log_refused_handshake(self, client, reason):
        if self.refused_handshakes.allows((client, reason)):
            logger.warning("TLS connection from %s refused: %s", client, reason)
