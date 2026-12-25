"""shinken-reload: the arbiter is stopped only when it can start with the new configuration."""

import importlib.machinery
import importlib.util
import os
import pwd
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from shinken.misc.sharedsecret import ENV_VARIABLE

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
def start_arbiter(tmp_path):
    """Start a process that looks like the running arbiter, with its pid file."""
    processes = []

    def start(*args):
        processes.append(subprocess.Popen([
            sys.executable, "-c", "import time; time.sleep(60)", "/usr/bin/shinken-arbiter",
            *map(str, args)]))
        # The kernel shows the arguments a little after the start
        command = Path("/proc/%d/cmdline" % processes[-1].pid)
        while b"shinken-arbiter" not in command.read_bytes():
            time.sleep(0.01)
        (tmp_path / "arbiterd.pid").write_text(str(processes[-1].pid))
        return processes[-1]

    yield start
    for process in processes:
        process.kill()
        process.wait()


@pytest.fixture
def arbiter(start_arbiter):
    return start_arbiter()


def write_config(tmp_path, *parts, name="shinken.cfg"):
    text = "".join(parts) % {"root": ROOT, "tmp": tmp_path}
    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).write_text(text)
    return str(tmp_path / name)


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


def test_errors_are_shown_when_the_arbiter_is_stopped(tmp_path):
    # They may be the reason
    write_config(tmp_path, VALID, INVALID)
    lines = reload(SHINKEN_CONFIG=str(tmp_path)).stderr.splitlines()
    assert lines[0].startswith("The arbiter does not run here (%s/arbiterd.pid)" % tmp_path)
    assert lines[1] == "The configuration has errors:"
    assert "broken-host" in lines[2]


# A file closed to the arbiter is the one of another account
not_root = pytest.mark.skipif(
    os.getuid() == 0, reason="needs an ordinary account: root reads all the files")
TLS = "use_ssl=1\nca_cert=\nserver_cert=%(tmp)s/server.cert\nserver_key=%(tmp)s/server.key\n"


@pytest.fixture
def certificate(tmp_path):
    """A certificate, its key, the key of another one, and closed files."""
    trustme = pytest.importorskip("trustme")
    pair, other = (trustme.CA().issue_cert("localhost") for _ in range(2))
    pair.cert_chain_pems[0].write_to_path(tmp_path / "server.cert")
    pair.private_key_pem.write_to_path(tmp_path / "server.key")
    other.private_key_pem.write_to_path(tmp_path / "other.key")
    pair.private_key_pem.write_to_path(tmp_path / "closed.key")
    (tmp_path / "closed.key").chmod(0)
    (tmp_path / "empty").touch()


@pytest.mark.parametrize("params, reason", [
    ("shared_secret_file=%(tmp)s/nowhere", "shared secret file %(tmp)s/nowhere: No such file"),
    ("shared_secret_file=%(tmp)s/empty", "the shared secret file %(tmp)s/empty is empty"),
    # A relative path starts from the workdir of the arbiter
    ("shared_secret_file=empty", "the shared secret file %(tmp)s/empty is empty"),
    pytest.param("shared_secret_file=%(tmp)s/closed.key",
                 "shared secret file %(tmp)s/closed.key: Permission denied", marks=not_root),
    ("use_ssl=1", "the SSL certificate /etc/shinken/certs/server.cert is missing"),
    (TLS + "server_key=%(tmp)s/nowhere", "the SSL key %(tmp)s/nowhere is missing"),
    (TLS + "server_key=%(tmp)s/other.key", "server_key %(tmp)s/other.key and ca_cert None: [X509"),
    pytest.param(TLS + "server_key=%(tmp)s/closed.key",
                 "server_key %(tmp)s/closed.key and ca_cert None: [Errno 13]", marks=not_root),
    (TLS + "ca_cert=%(tmp)s/nowhere", "%(tmp)s/nowhere of the SSL authority is missing"),
    (TLS + "ca_cert=%(tmp)s/empty", "ca_cert %(tmp)s/empty: "),
    ("workdir=/proc/nowhere", "Cannot use the directory '/proc/nowhere' (workdir): "),
    ("local_log=%(tmp)s/nowhere/a.log", "the log file '%(tmp)s/nowhere/a.log' failed with"),
    ("shinken_user=nobody-has-this-name", "The user nobody-has-this-name is unknown"),
    ("define arbiter {\n arbiter_name here\n address 192.0.2.1\n}",
     "The arbiter here cannot listen at its address 192.0.2.1, port 7770: "),
    ("define arbiter {\n arbiter_name here\n address no-such-host.invalid\n}",
     "The arbiter here cannot listen at its address no-such-host.invalid, port 7770: "),
])
def test_arbiter_that_could_not_start_again_is_kept(tmp_path, arbiter, certificate, params, reason):
    valid = VALID
    if "define arbiter" in params:
        valid = VALID[:VALID.index("define arbiter")]
    config = write_config(tmp_path, valid, params + "\n")
    result = reload("-c", config, "--force")
    assert result.returncode == 1
    first, *errors = result.stderr.splitlines()
    assert first == "The configuration has errors, the arbiter keeps the current one:"
    assert reason % {"tmp": tmp_path} in errors[0]
    assert all(re.search(r"\b(ERROR|CRITICAL): ", line) for line in errors)
    assert arbiter.poll() is None
    # Elsewhere, "shinken-arbiter -v" still says that the configuration is valid
    assert subprocess.run([sys.executable, str(ROOT / "bin" / "shinken-arbiter"), "-v", "-c",
                           config], capture_output=True, timeout=50, check=False).returncode == 0


def test_the_start_is_tried_beside_the_running_arbiter(tmp_path, arbiter, certificate):
    with socket.create_server(("127.0.0.1", 0)) as server:
        # It has the port, the pid file and the log
        config = write_config(tmp_path, VALID.replace(
            "address         localhost", "address localhost\n port %d" % server.getsockname()[1]),
            TLS)
        (tmp_path / "arbiterd.log").write_text("log")
        result = reload("-c", config, "--force")
    assert (result.returncode, result.stderr) == (0, "")
    assert arbiter.wait(10) == -signal.SIGTERM
    assert (tmp_path / "arbiterd.log").read_text() == "log"
    assert (tmp_path / "arbiterd.pid").read_text() == str(arbiter.pid)


def test_the_arbiter_gives_its_name_and_its_shared_secret(tmp_path, start_arbiter, monkeypatch):
    # -n when the machine has another name, and the variable of the systemd unit
    config = write_config(tmp_path, VALID.replace(
        "address         localhost", "address localhost\n host_name another-machine"))
    monkeypatch.setenv(ENV_VARIABLE, str(tmp_path / "secret"))
    arbiter = start_arbiter("-c", config, "--name", "arbiter-master")
    monkeypatch.undo()
    result = reload("-c", config, "--force")
    assert result.returncode == 1
    assert "cannot read the shared secret file %s/secret: No such" % tmp_path in result.stderr
    assert arbiter.poll() is None
    (tmp_path / "secret").write_text("secret")
    result = reload("-c", config, "--force")
    assert (result.returncode, result.stderr) == (0, "")
    assert arbiter.wait(10) == -signal.SIGTERM


def test_warnings_are_shown(tmp_path, arbiter):
    host = "define host {\n host_name h%d\n use no-such-template\n max_check_attempts 1\n}\n"
    config = write_config(tmp_path, VALID, *(host % number for number in range(30)))
    lines = reload("-c", config, "--force").stdout.splitlines()
    assert lines[0] == "The configuration is valid, the arbiter (pid %d) restarts" % arbiter.pid
    assert len(lines) == 22
    assert all(re.search(r"\bWARNING: ", line) for line in lines[1:-1])
    assert any("'no-such-template'" in line for line in lines)
    assert re.match(r"\.\.\. and \d+ others", lines[-1])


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
        *command, folder = call.split()
        assert command == ["check", "--try-start"]
        assert folder.startswith(str(tmp_path / "shinken-reload-"))
        assert not os.path.exists(folder)


@pytest.fixture
def container(tmp_path):
    """The environment of a container: its entrypoint, and the arbiter of the image."""
    (tmp_path / "bin").mkdir()
    entrypoint = tmp_path / "bin" / "shinken-entrypoint"
    entrypoint.write_text('#!/bin/sh\nexec sh "%s" "$@"\n' % (ROOT / "containers/entrypoint.sh"))
    entrypoint.chmod(0o755)
    (tmp_path / "bin" / "shinken-arbiter").symlink_to(ROOT / "bin" / "shinken-arbiter")
    return {"PATH": "%s:%s" % (tmp_path / "bin", os.environ["PATH"]), "TMPDIR": str(tmp_path),
            "SHINKEN_CONFIG": str(tmp_path / "etc"),
            "SHINKEN_RUNTIME_CONFIG": str(tmp_path / "copy"), "SHINKEN_CONTAINER_DNS": "1",
            "SHINKEN_MODULES_DIR": str(ROOT / "modules")}


@pytest.mark.parametrize("given", ["copy/prod.cfg", "etc/prod.cfg"])
def test_another_main_file_is_read_in_the_mounted_configuration(
        tmp_path, start_arbiter, container, given):
    # Not in the copy that the entrypoint made at the last start, always valid
    write_config(tmp_path, VALID, name="copy/prod.cfg")
    write_config(tmp_path, VALID, INVALID, name="etc/prod.cfg")
    arbiter = start_arbiter("-c", tmp_path / "copy" / "prod.cfg")
    result = reload("-c", str(tmp_path / given), **container)
    assert result.returncode == 1
    assert "%s/etc/prod.cfg" % tmp_path in result.stderr
    assert "broken-host" in result.stderr
    assert arbiter.poll() is None
    write_config(tmp_path, VALID, name="etc/prod.cfg")
    result = reload("-c", str(tmp_path / given), **container)
    assert (result.returncode, result.stderr) == (0, "")
    assert arbiter.wait(10) == -signal.SIGTERM


def test_pid_file_of_an_arbiter_with_another_main_file(tmp_path):
    # "podman exec ... shinken-reload", when the container has no shinken.cfg
    with pytest.raises(ValueError, match=r"\(/var/run/shinken/arbiterd\.pid\)"):
        load_script().find_arbiter(str(tmp_path / "shinken.cfg"))


def test_the_files_of_the_running_arbiter_are_checked(tmp_path, start_arbiter):
    first = write_config(tmp_path, VALID)
    second = write_config(tmp_path, INVALID, name="more.cfg")
    arbiter = start_arbiter("-d", "-c", first, "--config=" + second)
    for args in ([], ["-c", first]):
        result = reload("--force", *args, SHINKEN_CONFIG=str(tmp_path))
        assert result.returncode == 1
        assert "broken-host" in result.stderr
    # The one of another arbiter, valid: this one would not read it
    other = write_config(tmp_path, VALID, name="other.cfg")
    result = reload("--force", "-c", other)
    assert (result.returncode, result.stderr) == (
        1, "The arbiter (pid %d) does not read %s, but %s, %s\n" % (
            arbiter.pid, other, first, second))
    assert arbiter.poll() is None


@not_root
@pytest.mark.parametrize("name, params", [
    ("shared_secret", ""),
    ("certs/server.key", TLS.replace("%(tmp)s", "%(tmp)s/etc/certs")),
])
def test_file_closed_by_a_strict_umask_in_a_container(
        tmp_path, arbiter, container, certificate, name, params):
    # Rewritten by root, for example by a certificate that is renewed
    write_config(tmp_path, VALID, params, name="etc/shinken.cfg")
    (tmp_path / "etc" / "shared_secret").write_text("secret")
    (tmp_path / "etc" / "certs").mkdir()
    for pem in ("server.cert", "server.key"):
        (tmp_path / pem).rename(tmp_path / "etc" / "certs" / pem)
    closed = tmp_path / "etc" / name
    closed.chmod(0)
    container.pop(ENV_VARIABLE, None)
    env = {**container, ENV_VARIABLE: ""}
    result = reload(**env)
    assert result.returncode == 1
    assert "Permission denied" in result.stderr
    assert str(closed) in result.stderr
    assert arbiter.poll() is None
    closed.chmod(0o600)
    result = reload(**env)
    assert (result.returncode, result.stderr) == (0, "")
    assert arbiter.wait(10) == -signal.SIGTERM


@pytest.mark.parametrize("arguments, files, name", [
    (["-c", "/a.cfg"], ["/a.cfg"], None),
    (["-dc", "/a.cfg", "-n", "one", "-c/b.cfg"], ["/a.cfg", "/b.cfg"], "one"),
    (["--debugfile", "/x", "--config=/a.cfg", "--json-logs"], ["/a.cfg"], None),
    # Relative to a folder that is no longer the one of the daemon
    (["-c", "etc/a.cfg", "--name=two"], [], "two"),
    ([], [], None),
])
def test_main_options_of_a_command_line(arguments, files, name):
    assert load_script().main_options(arguments) == (files, name)


STATUS = ("Name:\tshinken-arbiter\nUid:\t%d\t1\t1\t1\nGid:\t7\t1\t1\t1\nGroups:\t%s \n"
          "CapEff:\t%016x\n")


def test_root_checks_with_the_account_of_the_arbiter(tmp_path, monkeypatch):
    # A file that only root can read is valid for root, and stops the arbiter
    script = load_script()
    calls = []
    for name in ("setgroups", "setgid", "setuid"):
        monkeypatch.setattr(os, name, lambda value, name=name: calls.append((name, value)))
    (tmp_path / "42").mkdir()
    (tmp_path / "42" / "status").write_text(STATUS % (996, "7 8", 0))
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="user%d" % uid))
    # Group 9: added to the user since the start of the arbiter, that will have it
    monkeypatch.setattr(os, "getgrouplist", lambda user, gid: {("user996", 7): [7, 9]}[user, gid])
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    script.become_user_of(42, str(tmp_path))
    assert calls == []
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    script.become_user_of(42, str(tmp_path))
    assert calls == [("setgroups", [7, 8, 9]), ("setgid", 7), ("setuid", 996)]

    # Root of a container without this capability
    def refused(_value):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "setgroups", refused)
    with pytest.raises(SystemExit, match=r"Operation not permitted.*\(uid 996\) instead of root"):
        script.become_user_of(42, str(tmp_path))
    (tmp_path / "42" / "status").write_text(STATUS % (0, "7 8", 0))
    script.become_user_of(42, str(tmp_path))


@pytest.mark.parametrize("uid, groups, capabilities, expected", [
    (996, "7 8", 0, True),
    # SupplementaryGroups= then AmbientCapabilities= of the systemd unit of the arbiter
    (996, "7 8 9", 0, False),
    (996, "7 8", 0x400, False),
    (0, "", 0, False),
])
def test_rights_of_the_arbiter(tmp_path, uid, groups, capabilities, expected):
    for pid, values in ("self", (996, "8 10", 0x2000)), ("42", (uid, groups, capabilities)):
        (tmp_path / pid).mkdir()
        (tmp_path / pid / "status").write_text(STATUS % values)
    assert load_script().has_rights_of(42, str(tmp_path)) is expected


def test_start_is_not_tried_with_less_rights_than_the_arbiter(
        tmp_path, arbiter, monkeypatch, capsys):
    # It may well read the secret that we cannot
    script = load_script()
    monkeypatch.setattr(script, "has_rights_of", lambda pid: False)
    monkeypatch.setattr(sys, "argv", [SCRIPT, "--force", "-c", write_config(
        tmp_path, VALID, "shared_secret_file=%(tmp)s/nowhere\n")])
    script.main()
    first, second, *warnings = capsys.readouterr().out.splitlines()
    assert first == "The configuration is valid, the arbiter (pid %d) restarts" % arbiter.pid
    assert second.startswith("Its start was not tried, because it has more rights")
    assert any("%s/nowhere" % tmp_path in line for line in warnings)
    assert arbiter.wait(10) == -signal.SIGTERM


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
    lines = (ROOT / "setup.cfg").read_text().splitlines()
    assert "bin/shinken-reload" in [line.strip() for line in lines]
