"""shinken-reload: the arbiter is stopped only when the new configuration is valid."""

import importlib.machinery
import importlib.util
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = str(ROOT / "bin" / "shinken-reload")

VALID = """
modules_dir=%(root)s/modules
lock_file=%(tmp)s/arbiterd.pid
workdir=%(tmp)s
local_log=%(tmp)s/arbiterd.log
define arbiter {
    arbiter_name    arbiter-master
    address         localhost
}
"""
INVALID = """
define host {
    host_name           broken-host
    check_command       no-such-command
    max_check_attempts  1
}
"""


@pytest.fixture
def arbiter(tmp_path):
    """A process that looks like the running arbiter, with its pid file."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)",
                                "shinken-arbiter"])
    (tmp_path / "arbiterd.pid").write_text(str(process.pid))
    yield process
    process.kill()
    process.wait()


def write_config(tmp_path, *parts):
    text = "".join(parts) % {"root": ROOT, "tmp": tmp_path}
    (tmp_path / "shinken.cfg").write_text(text)
    return str(tmp_path / "shinken.cfg")


def reload(*args, **env):
    return subprocess.run([sys.executable, SCRIPT, *args], env={**os.environ, **env},
                          capture_output=True, text=True, timeout=50, check=False)


def load_script():
    loader = importlib.machinery.SourceFileLoader("shinken_reload", SCRIPT)
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("shinken_reload", loader))
    loader.exec_module(module)
    return module


def test_valid_configuration_restarts_the_arbiter(tmp_path, arbiter):
    result = reload("-c", write_config(tmp_path, VALID), "--force")
    assert (result.returncode, result.stderr) == (0, "")
    assert "the arbiter (pid %d) restarts" % arbiter.pid in result.stdout
    assert arbiter.wait(10) == -signal.SIGTERM


def test_broken_configuration_keeps_the_arbiter(tmp_path, arbiter):
    # As the commands of Thruk do: the path comes from the environment
    write_config(tmp_path, VALID, INVALID)
    result = reload("--force", SHINKEN_CONFIG=str(tmp_path))
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[0] == "The configuration has errors, the arbiter keeps the current one:"
    assert "broken-host" in result.stderr
    assert all("ERROR" in line for line in lines[1:])
    assert arbiter.poll() is None


def test_unreadable_configuration_keeps_the_arbiter(tmp_path, arbiter):
    result = reload("-c", str(tmp_path / "missing.cfg"), "--force")
    assert result.returncode == 1
    assert "missing.cfg" in result.stderr
    assert arbiter.poll() is None


def test_in_a_container_the_entrypoint_checks_the_configuration(tmp_path, arbiter):
    write_config(tmp_path, VALID)
    entrypoint = tmp_path / "bin" / "shinken-entrypoint"
    entrypoint.parent.mkdir()
    entrypoint.write_text('#!/bin/sh\necho "$* $SHINKEN_RUNTIME_CONFIG" >>"$CALLS"\n'
                          'echo "Checked 5 hosts"\n'
                          'echo "ERROR: x in $SHINKEN_RUNTIME_CONFIG/hosts/x.cfg:3"\n'
                          'exit "$STATUS"\n')
    entrypoint.chmod(0o755)
    env = {"PATH": "%s:%s" % (entrypoint.parent, os.environ["PATH"]), "TMPDIR": str(tmp_path),
           "SHINKEN_CONFIG": str(tmp_path), "SHINKEN_RUNTIME_CONFIG": "/used/by/the/arbiter",
           "CALLS": str(tmp_path / "calls")}
    result = reload(STATUS="1", **env)
    assert result.returncode == 1
    # With the path of the file to correct, not the one of the copy
    assert result.stderr.splitlines()[1:] == ["ERROR: x in %s/hosts/x.cfg:3" % tmp_path]
    assert arbiter.poll() is None
    # The container has a restart policy: no --force needed
    result = reload(STATUS="0", **env)
    assert result.returncode == 0, result.stderr
    assert arbiter.wait(10) == -signal.SIGTERM
    for call in (tmp_path / "calls").read_text().splitlines():
        command, folder = call.split()
        assert command == "check"
        assert folder.startswith(str(tmp_path / "shinken-reload-"))
        assert not os.path.exists(folder)


@pytest.mark.parametrize("pid", ["", "pid", "4194999", None])
def test_only_an_arbiter_receives_the_signal(tmp_path, pid):
    # No arbiter, or a pid file left by a crash whose number went to another process
    other = subprocess.Popen(["sleep", "60"])
    try:
        (tmp_path / "arbiterd.pid").write_text(str(other.pid) if pid is None else pid)
        result = reload("-c", write_config(tmp_path, VALID), "--force")
        assert result.returncode == 1
        assert "The arbiter does not run here (%s/arbiterd.pid)" % tmp_path in result.stderr
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_arbiter_that_nothing_restarts_is_kept(tmp_path, arbiter, monkeypatch):
    script = load_script()
    monkeypatch.setattr(script, "is_restarted", lambda pid: False)
    monkeypatch.setattr(sys, "argv", [SCRIPT, "-c", write_config(tmp_path, VALID)])
    with pytest.raises(SystemExit, match="nothing would start it again"):
        script.main()
    assert arbiter.poll() is None


@pytest.mark.parametrize("cgroup, expected", [
    ("0::/system.slice/shinken-arbiter.service\n", True),
    ("12:cpu:/\n1:name=systemd:/system.slice/shinken-arbiter.service\n", True),
    ("0::/user.slice/user-1000.slice/session-3.scope\n", False),
    ("0::/\n", False),
])
def test_systemd_service_is_recognised(tmp_path, monkeypatch, cgroup, expected):
    monkeypatch.setenv("PATH", str(tmp_path))
    (tmp_path / "42").mkdir()
    (tmp_path / "42" / "cgroup").write_text(cgroup)
    assert load_script().is_restarted(42, str(tmp_path)) is expected


@pytest.mark.parametrize("name", ["reload-shinken", "restart-shinken"])
def test_shipped_commands_use_it(name):
    lines = (ROOT / "etc" / "commands" / (name + ".cfg")).read_text().splitlines()
    assert [line.split()[1:] for line in lines if line.split()[:1] == ["command_line"]] == [
        ["shinken-reload"]]
    assert "    bin/shinken-reload" in (ROOT / "setup.cfg").read_text().splitlines()
