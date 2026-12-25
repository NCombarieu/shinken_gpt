"""File descriptors of the daemons: the ones they close, the ones they wait for."""

import os
import socket
import subprocess
import sys

import pytest

from shinken.daemon import Daemon

CLOSE_FDS = """
import os, resource, time
from shinken.daemon import Daemon
# The limit of a container can be one billion descriptors
resource.getrlimit = lambda which: (1024, 10 ** 9)
kept, closed = os.pipe()
high = os.dup2(closed, 200)
start = time.monotonic()
Daemon.close_fds(None, (kept, 2))
os.write(2, b'%.1f' % (time.monotonic() - start))
for fd, is_open in ((kept, True), (2, True), (0, False), (1, False), (closed, False),
                    (high, False)):
    try:
        os.fstat(fd)
        assert is_open, fd
    except OSError:
        assert not is_open, fd
"""


def test_close_fds_with_a_high_limit():
    process = subprocess.run([sys.executable, "-c", CLOSE_FDS], capture_output=True, text=True,
                             timeout=20)
    assert process.returncode == 0, process.stderr
    assert float(process.stderr) < 1


def test_error_of_select_is_the_real_one():
    daemon = Daemon.__new__(Daemon)
    left, right = socket.socketpair()
    try:
        right.send(b"x")
        assert daemon.get_socks_activity([left], 5) == [left]
        number = os.dup(left.fileno())
        os.close(number)
        with pytest.raises(OSError, match="Bad file descriptor"):
            daemon.get_socks_activity([number], 0)
    finally:
        left.close()
        right.close()
