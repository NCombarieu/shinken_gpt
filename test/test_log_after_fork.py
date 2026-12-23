"""Processes forked while a thread of the daemon is writing in the log."""

import io
import logging
import multiprocessing
import os
import signal
import threading
import time

import pytest

from shinken.log import logger
from shinken_test import time_hacker

fork = multiprocessing.get_context("fork")


class SlowFile(io.RawIOBase):
    """Each write takes half a second, the first one tells that it began."""

    def __init__(self):
        self.writing = threading.Event()

    def writable(self):
        return True

    def write(self, data):
        self.writing.set()
        time_hacker.original_time_sleep(0.5)
        return len(data)


@pytest.fixture(params=[logger.name, None], ids=["Shinken", "root"])
def slow_file(request):
    """A file of the log, added to the logger of Shinken or to the root logger."""
    log = logging.getLogger(request.param)
    slow_file = SlowFile()
    handler = logging.StreamHandler(io.TextIOWrapper(io.BufferedWriter(slow_file)))
    log.addHandler(handler)
    yield slow_file
    log.removeHandler(handler)


def log_in_a_child():
    process = fork.Process(target=logger.warning, args=("in the child",))
    process.start()
    process.join(10)
    hung = process.is_alive()
    process.kill()
    process.join()
    return "hung" if hung else process.exitcode


def test_child_can_log(slow_file):
    thread = threading.Thread(target=logger.warning, args=("in a thread",))
    thread.start()
    slow_file.writing.wait(10)
    assert log_in_a_child() == 0
    thread.join(10)
    # Everything is unlocked in the parent
    other = threading.Thread(target=logger.warning, args=("in another thread",))
    other.start()
    other.join(10)
    assert not other.is_alive()


def test_blocked_console_does_not_block_the_fork(slow_file):
    release = threading.Event()
    slow_file.write = lambda data: slow_file.writing.set() or release.wait(30) and len(data)
    thread = threading.Thread(target=logger.warning, args=("nobody reads this",))
    thread.start()
    slow_file.writing.wait(10)
    start = time.monotonic()
    process = fork.Process(target=int)
    process.start()
    assert time.monotonic() - start < 5
    release.set()
    process.join(10)
    thread.join(10)
    assert process.exitcode == 0


def test_forks_of_several_threads():
    # Without multiprocessing: it flushes stdout at each start, without any lock
    codes = []

    def log_in_a_child():
        pid = os.fork()
        if not pid:
            signal.alarm(10)
            logger.warning("in the child")
            os._exit(0)
        codes.append(os.waitpid(pid, 0)[1])

    for _ in range(20):
        threads = [threading.Thread(target=log_in_a_child) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
    assert codes == [0] * 80
