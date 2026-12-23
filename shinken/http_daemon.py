#!/usr/bin/env python3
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

import base64
import hmac
import inspect
import json
import socket
import threading
import time
import traceback
import zlib

import bottle

from .log import logger
from shinken.http_server import TRUST_CLIENT, LazySSLAdapter, Server
from shinken.misc.common import RateLimiter
from shinken.misc.sharedsecret import HEADER as SECRET_HEADER
from shinken.safepickle import SafeUnpickler
from shinken.stats import statsmgr

bottle.debug(False)

# Largest HTTP request body accepted by a daemon. A whole configuration part or
# a whole batch of results or broks travels in one request (about 1 MB for 200
# hosts with 10 services each): this limit only stops runaway requests.
MAX_REQUEST_SIZE = 1024 ** 3

# Largest argument once decompressed: a configuration compresses about 10 times,
# a zlib bomb about 1000 times.
MAX_ARGUMENT_SIZE = 4 * MAX_REQUEST_SIZE

# Above MEMFILE_MAX (100 KB by default), Bottle silently moves a POST field from
# request.forms to request.files, where the arguments are not looked for.
bottle.BaseRequest.MEMFILE_MAX = MAX_REQUEST_SIZE


class InvalidWorkDir(Exception):
    pass


class UnusableCertificate(InvalidWorkDir):
    pass


class PortNotFree(Exception):
    pass


def decompress(data):
    """Decompress a zlib stream of at most MAX_ARGUMENT_SIZE bytes.

    :raise ValueError: if the stream is larger, truncated or not zlib data
    """
    decompressor = zlib.decompressobj()
    try:
        result = decompressor.decompress(data, MAX_ARGUMENT_SIZE)
    except zlib.error as exp:
        raise ValueError(str(exp)) from exp
    if decompressor.unconsumed_tail:
        raise ValueError("more than %d bytes once decompressed" % MAX_ARGUMENT_SIZE)
    if not decompressor.eof:
        raise ValueError("truncated zlib data")
    return result


def limit_request_size(app):
    """WSGI middleware: answer 413 to a request larger than MAX_REQUEST_SIZE."""
    refusals = RateLimiter()

    def limited_app(environ, start_response):
        size = int(environ.get('CONTENT_LENGTH') or 0)
        if size <= MAX_REQUEST_SIZE:
            return app(environ, start_response)
        client = environ.get('REMOTE_ADDR')
        if refusals.allows(client):
            # The secret was not checked: the client could write lines of its choice
            path = environ.get('PATH_INFO', '')[:200].encode('unicode_escape').decode('ascii')
            logger.error("HTTP request %s from %s refused: its body has %d bytes, the maximum "
                         "is %d (MAX_REQUEST_SIZE in shinken/http_daemon.py)",
                         path, client, size, MAX_REQUEST_SIZE)
        answer = b'Request too large'
        start_response('413 Request Entity Too Large',
                       [('Content-Type', 'text/plain'), ('Content-Length', str(len(answer)))])
        return [answer]
    return limited_app


def error_page(error):
    """Body of an error, in plain text.

    The page of Bottle repeats the address that was asked. A client without the secret could
    get a long answer, not read it, and so keep a thread.
    """
    bottle.response.content_type = 'text/plain; charset=UTF-8'
    return 'Not found' if error.status_code == 404 else str(error.body)


class CherootServer(bottle.ServerAdapter):
    """Bottle adapter that constructs a maintained Cheroot WSGI server."""

    def run(self, handler):  # pragma: no cover
        daemon_thread_pool_size = self.options["daemon_thread_pool_size"]
        server = Server(
            (self.host, self.port),
            handler,
            numthreads=daemon_thread_pool_size,
            shutdown_timeout=1,
            # Connections that the kernel keeps until we accept them, 5 by default. It drops
            # the others: a burst of them made our clients wait one second or more
            request_queue_size=128,
        )
        logger.info(
            "Initializing a Cheroot backend with %d threads",
            daemon_thread_pool_size,
        )
        if self.options["use_ssl"]:
            files = [self.options[name] or None for name in ("ssl_cert", "ssl_key", "ca_cert")]
            try:
                server.ssl_adapter = LazySSLAdapter(*files)
            except OSError as exp:
                raise UnusableCertificate(
                    "cannot use server_cert %s, server_key %s and ca_cert %s: %s"
                    % (*files, exp)) from exp
        return server


class CherootBackend:
    def __init__(self, host, port, use_ssl, ca_cert, ssl_key,
                 ssl_cert, hard_ssl_name_check, daemon_thread_pool_size):
        self.port = port
        self.use_ssl = use_ssl
        try:
            adapter = CherootServer(
                host=host,
                port=port,
                use_ssl=use_ssl,
                ca_cert=ca_cert,
                ssl_key=ssl_key,
                ssl_cert=ssl_cert,
                hard_ssl_name_check=hard_ssl_name_check,
                daemon_thread_pool_size=daemon_thread_pool_size,
            )
            app = bottle.default_app()
            app.default_error_handler = error_page
            self.srv = adapter.run(limit_request_size(app))
        except OSError as exp:
            msg = "Error: Sorry, the port %d is not free: %s" % (self.port, str(exp))
            raise PortNotFree(msg) from exp
        except UnusableCertificate:
            raise
        except Exception as exc:
            logger.error("Error: the http port cannot be open: %s", traceback.format_exc())
            raise InvalidWorkDir(exc) from exc

    def get_sockets(self):
        return []

    def close_listening_socket(self):
        """Close this process' copy of the listening socket.

        Called in a forked child (worker, manager): the parent server keeps
        its own socket, but the child must not keep the port bound if it
        outlives its parent.
        """
        sock = getattr(self.srv, 'socket', None)
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def stop(self):
        try:
            self.srv.stop()
        except Exception as exp:
            logger.warning("Cannot stop the Cheroot backend: %s", exp)

    def run(self):
        try:
            self.srv.start()
        except OSError as exp:
            msg = "Error: Sorry, the port %d is not free: %s" % (self.port, str(exp))
            raise PortNotFree(msg) from exp
        finally:
            try:
                self.srv.stop()
            except Exception:
                pass


class FairLock:
    """The lock that the main loop of a daemon and its HTTP requests share.

    The main loop keeps it, except when it waits. The one of a broker releases it and takes it
    again at once: with an ordinary lock, the request that waits for it is most often too late,
    and tries again at the next turn, for ten turns or more. Here, the main loop does not take
    it back before the request that waits.
    """

    def __init__(self):
        self.lock = threading.RLock()
        # Held by the next one that will have the lock, until it has it
        self.next = threading.Lock()

    def acquire(self):
        with self.next:
            self.lock.acquire()

    def release(self):
        self.lock.release()


class HTTPDaemon:
    # Endpoints open to anybody: the health checks only need to know that the
    # daemon answers, for how long its main loop has not, and that it can talk
    # to the others
    PUBLIC_ENDPOINTS = frozenset(['ping', 'main_loop_age', 'secret_problem'])

    def __init__(self, host, port, http_backend, use_ssl, ca_cert,
                 ssl_key, ssl_cert, hard_ssl_name_check, daemon_thread_pool_size,
                 shared_secret='', allow_unauthenticated=False):
        """
        :param str shared_secret: value that each request must carry; without
            it, everything is refused but the public endpoints
        :param bool allow_unauthenticated: accept the requests without the
            secret, only meant for the time of a migration
        """
        self.port = port
        self.host = host
        self.srv = None
        self.shared_secret = shared_secret
        self.allow_unauthenticated = allow_unauthenticated
        self.refusals = RateLimiter()
        if self.port == 0:
            return

        self.use_ssl = use_ssl
        self.registered_fun = {}
        self.registered_fun_names = []
        self.registered_fun_defaults = {}

        protocol = "https" if use_ssl else "http"
        self.uri = "%s://%s:%s" % (protocol, self.host, self.port)
        logger.info("Opening HTTP socket at %s", self.uri)

        self.srv = CherootBackend(
            host,
            port,
            use_ssl,
            ca_cert,
            ssl_key,
            ssl_cert,
            hard_ssl_name_check,
            daemon_thread_pool_size,
        )
        logger.debug("HTTP backend initialized: %s", self.srv)
        self.lock = FairLock()

    def get_sockets(self):
        if self.port == 0 or self.srv is None:
            return []
        return self.srv.get_sockets()

    def run(self):
        self.srv.run()

    def close_listening_sockets(self):
        """Close, in a forked child process, the inherited listening socket.

        The parent daemon is not affected: only the child's file descriptor
        is closed. See :meth:`CherootBackend.close_listening_socket`.
        """
        srv = self.srv
        if srv is None:
            return
        close = getattr(srv, 'close_listening_socket', None)
        if close is not None:
            close()
        for sock in self.get_sockets():
            try:
                sock.close()
            except OSError:
                pass

    def authenticate(self, endpoint):
        """Refuse the current request with 401 if it does not carry the secret.

        The body is not read. The server drops it: see shinken/http_server.py.
        """
        # raw(): the bytes of the header as they are, get_header() decodes them as UTF-8
        received = bottle.request.headers.raw(SECRET_HEADER, '').encode('latin-1')
        accepted = bool(self.shared_secret) \
            and hmac.compare_digest(received, self.shared_secret.encode('ascii'))
        if accepted or self.allow_unauthenticated:
            bottle.request.environ[TRUST_CLIENT]()
        if accepted or endpoint in self.PUBLIC_ENDPOINTS:
            return

        if not self.shared_secret:
            problem = "this daemon has no shared secret"
        elif received:
            problem = "its shared secret is not ours"
        else:
            problem = "it has no shared secret"
        client = bottle.request.environ.get('REMOTE_ADDR')
        may_log = self.refusals.allows((client, problem))
        if self.allow_unauthenticated:
            if may_log:
                logger.warning("HTTP request %s from %s accepted although %s: "
                               "http_allow_unauthenticated is set", endpoint, client, problem)
            return
        if may_log:
            logger.warning("HTTP request %s from %s refused (401): %s", endpoint, client, problem)
        raise bottle.HTTPError(401, "Shared secret required")

    def secret_problem(self, secret_of_file):
        """Return why this daemon refuses the others, or is about to; '' if it does not.

        Anybody can read it, and Podman does not start the arbiter before the other daemons are
        healthy: it must not depend on what a client sends, which can be a stranger or a machine
        that was removed. If two machines have different secrets, the arbiter knows it, because
        its own requests are refused: see Arbiter.secret_problem().

        :param str secret_of_file: what this daemon would read if it started now, '' if unknown
        """
        if self.allow_unauthenticated:
            return ''
        if not self.shared_secret:
            return ('it has no shared secret and refuses the other daemons: create the secret or '
                    'copy it (see shinken-secret), then restart this daemon')
        if secret_of_file and secret_of_file != self.shared_secret:
            return 'the file of its shared secret has changed since it started: restart it'
        return ''

    def register(self, obj):
        methods = inspect.getmembers(obj, predicate=inspect.ismethod)
        merge = [fname for (fname, _function) in methods if fname in self.registered_fun_names]
        if merge:
            methods_in = [
                method.__name__
                for method in obj.__class__.__dict__.values()
                if inspect.isfunction(method)
            ]
            methods = [method for method in methods if method[0] in methods_in]

        for fname, function in methods:
            if fname.startswith("_"):
                continue

            argspec = inspect.getfullargspec(function)
            args = list(argspec.args)
            defaults = argspec.defaults
            if defaults:
                default_args = zip(args[-len(defaults):], defaults)
                self.registered_fun_defaults[fname] = dict(default_args)
            if "self" in args:
                args.remove("self")

            self.registered_fun_names.append(fname)
            self.registered_fun[fname] = function

            def register_callback(callback_name, callback_args, callback, lock):
                def f_wrapper():
                    try:
                        # Before anything is read from the request
                        self.authenticate(callback_name)
                        return call_endpoint()
                    except bottle.HTTPResponse:
                        # An answer chosen on purpose (400, 403...)
                        raise
                    except Exception:
                        # Bottle would only write the traceback on stderr, which is
                        # /dev/null in a daemon. The client gets no detail.
                        logger.error("HTTP request %s from %s failed: %s", callback_name,
                                     bottle.request.environ.get('REMOTE_ADDR'),
                                     traceback.format_exc())
                        raise bottle.HTTPError(500, "Internal Server Error, "
                                                    "see the log of the daemon") from None

                def bad_request(message, reason=''):
                    logger.warning("HTTP request %s from %s refused: %s %s", callback_name,
                                   bottle.request.environ.get('REMOTE_ADDR'), message, reason)
                    return bottle.HTTPError(400, message)

                def call_endpoint():
                    t0 = time.time()
                    args_time = aqu_lock_time = calling_time = json_time = 0
                    need_lock = getattr(callback, "need_lock", True)

                    values = {}
                    method = getattr(callback, "method", "get").lower()
                    for argument_name in callback_args:
                        value = None
                        if method == "post":
                            value = bottle.request.forms.get(argument_name, None)
                            if value is not None:
                                try:
                                    value = SafeUnpickler.loads(
                                        decompress(base64.b64decode(value)))
                                except Exception as exp:
                                    # A damaged pickle can raise about anything
                                    raise bad_request(
                                        "Invalid argument %s" % argument_name,
                                        "(%s: %s)" % (type(exp).__name__, exp)) from None
                        elif method == "get":
                            value = bottle.request.query.get(argument_name, None)

                        if value is None:
                            default_args = self.registered_fun_defaults.get(callback_name, {})
                            if argument_name not in default_args:
                                raise bad_request("Missing argument %s" % argument_name)
                            value = default_args[argument_name]
                        values[argument_name] = value

                    t1 = time.time()
                    args_time = t1 - t0

                    if need_lock:
                        logger.debug("HTTP: calling lock for %s", callback_name)
                        lock.acquire()

                    t2 = time.time()
                    aqu_lock_time = t2 - t1

                    try:
                        result = callback(**values)
                    finally:
                        if need_lock:
                            lock.release()

                    t3 = time.time()
                    calling_time = t3 - t2

                    encoding = getattr(callback, "encode", "json")
                    if encoding == "raw" or isinstance(
                        result, (bytes, bytearray, memoryview)
                    ):
                        payload = bytes(result)
                        bottle.response.content_type = "application/octet-stream"
                    else:
                        payload = json.dumps(result)
                        bottle.response.content_type = "application/json"
                    t4 = time.time()
                    json_time = t4 - t3

                    global_time = t4 - t0
                    logger.debug(
                        "Debug perf: %s [args:%s] [aqu_lock:%s][calling:%s] [json:%s] [global:%s]",
                        callback_name,
                        args_time,
                        aqu_lock_time,
                        calling_time,
                        json_time,
                        global_time,
                    )
                    timings = [
                        ("args", args_time),
                        ("aqulock", aqu_lock_time),
                        ("calling", calling_time),
                        ("json", json_time),
                        ("global", global_time),
                    ]
                    for key, elapsed in timings:
                        statsmgr.timing(
                            "http.%s.%s" % (callback_name, key),
                            elapsed,
                            "perf",
                        )

                    return payload

                bottle.route(
                    "/" + callback_name,
                    callback=f_wrapper,
                    method=getattr(callback, "method", "get").upper(),
                )
                dashed_name = callback_name.replace("_", "-")
                if dashed_name != callback_name:
                    bottle.route(
                        "/" + dashed_name,
                        callback=f_wrapper,
                        method=getattr(callback, "method", "get").upper(),
                    )

            register_callback(fname, args, function, self.lock)

        def slash():
            return "OK"

        bottle.route("/", callback=slash)

    def unregister(self, obj):
        return

    def handleRequests(self, socket_descriptor):
        self.srv.handle_request()

    def shutdown(self):
        if self.srv is not None:
            self.srv.stop()
            self.srv = None


# TODO: clean this hack: see usage within basemodule & http_daemon.
daemon_inst = None
