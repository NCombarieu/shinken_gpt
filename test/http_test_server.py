"""Start a real HTTPDaemon in a thread, for the transport tests."""

import contextlib
import socket
import threading
import time

import bottle

from shinken import http_client
from shinken.http_daemon import HTTPDaemon

SECRET = "secret-of-the-tests"


def unused_local_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def http_daemon_serving(api, use_ssl=False, ca_cert="", ssl_key="", ssl_cert="",
                        shared_secret=SECRET, owner=None, **options):
    """Serve the methods of ``api`` with an HTTPDaemon, yield the port.

    The clients created in the meantime send SECRET and trust ``ca_cert``, unless
    they choose something else. ``owner`` is the Shinken daemon that knows this server.
    """
    port = unused_local_port()
    client_defaults = dict(http_client._client_defaults)
    http_client.set_client_defaults(shared_secret=SECRET, ca_cert=ca_cert)
    # Routes go to the last Bottle application: give each server its own.
    bottle.app.push()
    try:
        daemon = HTTPDaemon("127.0.0.1", port, "cheroot", use_ssl, ca_cert, ssl_key,
                            ssl_cert, False, 2, shared_secret, **options)
        daemon.register(api)
        if owner is not None:
            owner.http_daemon = daemon
        thread = threading.Thread(target=daemon.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not daemon.srv.srv.ready:
                assert thread.is_alive() and time.monotonic() < deadline, \
                    "the HTTP daemon did not start"
                time.sleep(0.01)
            yield port
        finally:
            daemon.shutdown()
            thread.join(5)
    finally:
        bottle.app.pop()
        http_client._client_defaults.update(client_defaults)
