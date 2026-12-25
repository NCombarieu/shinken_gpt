"""Shinken gives live objects to its child processes: it needs "fork"."""

import subprocess
import sys

import pytest


def run_python(code):
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          timeout=50)
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def test_importing_shinken_selects_fork():
    assert run_python("import shinken, multiprocessing;"
                      "print(multiprocessing.get_start_method())") == ["fork"]


def test_a_method_already_chosen_is_kept():
    assert run_python("import multiprocessing; multiprocessing.set_start_method('spawn');"
                      "import shinken; print(multiprocessing.get_start_method())") == ["spawn"]


@pytest.mark.parametrize("module, daemon", [
    ("pollerdaemon", "Poller(None, False, False, False, None, None)"),
    ("schedulerdaemon", "Shinken(None, False, False, False, None)"),
    ("brokerdaemon", "Broker(None, False, False, False, None)"),
])
def test_the_manager_of_a_daemon_starts(module, daemon):
    code = """
from shinken.daemons.%s import *
from shinken.http_daemon import HTTPDaemon
daemon = %s
daemon.http_daemon = HTTPDaemon("127.0.0.1", 0, "auto", False, "", "", "", False, 2)
manager = daemon._create_manager()
queue = manager.Queue()
queue.put("through the manager")
print(queue.get(timeout=20))
# Its port could be the one of Livestatus
print(isinstance(manager.address, tuple))
manager.shutdown()
""" % (module, daemon)
    assert run_python(code)[-4:] == ["through", "the", "manager", "False"]
