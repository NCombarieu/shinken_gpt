"""containers/entrypoint.sh: the configuration given to the daemons of the containers."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = str(ROOT / "containers" / "entrypoint.sh")
SATELLITES = ("scheduler", "poller", "reactionner", "broker", "receiver")


@pytest.fixture
def container(tmp_path):
    """An image where the daemons only print their arguments, and an empty configuration."""
    class Container:
        etc = tmp_path / "etc"
        runtime = tmp_path / "runtime"
        env = {"PATH": "%s:/usr/bin:/bin" % (tmp_path / "bin"),
               "SHINKEN_CONFIG": str(etc), "SHINKEN_RUNTIME_CONFIG": str(runtime),
               "SHINKEN_SHARED_SECRET_FILE": "/dev/null", "SHINKEN_CONTAINER_DNS": "1"}

        def write(self, name, text):
            (self.etc / name).parent.mkdir(parents=True, exist_ok=True)
            (self.etc / name).write_bytes(text.encode())

        def run(self, *args, **env):
            return subprocess.run(["sh", ENTRYPOINT, *args], env={**self.env, **env},
                                  capture_output=True, text=True, timeout=60, check=False)

        def rewrite(self, text, name="objects/daemons.cfg", **env):
            """What a .cfg file of the configuration becomes."""
            self.write(name, text)
            result = self.run("true", **env)
            assert (result.returncode, result.stderr) == (0, "")
            assert (self.etc / name).read_bytes() == text.encode()  # never changed
            return (self.runtime / name).read_bytes().decode()

    for role in ("arbiter", *SATELLITES):
        daemon = tmp_path / "bin" / ("shinken-" + role)
        daemon.parent.mkdir(exist_ok=True)
        daemon.write_text('#!/bin/sh\necho "$(basename "$0") $*"\n')
        daemon.chmod(0o755)
    container = Container()
    container.write("shinken.cfg", "modules_dir=/var/lib/shinken/modules\ncfg_dir=objects\n")
    for role in SATELLITES:
        container.write("daemons/%sd.ini" % role, "[daemon]\nmodules_dir = modules\n")
    return container


def satellite(kind, name, address, end="\n"):
    return end.join(["define %s {" % kind, "\t%s_name\t%s" % (kind, name),
                     "    address         %s" % address, "    port 1", "}", ""])


@pytest.mark.parametrize("address", ["localhost", "127.0.0.1", "LOCALHOST", "::1",
                                     "localhost ; local", "localhost;local"])
@pytest.mark.parametrize("kind", SATELLITES)
def test_local_address_becomes_the_name_of_the_container(container, kind, address):
    tail = address[len("localhost"):] if ";" in address else ""
    # Wherever the object is: the configuration has no mandatory layout
    assert container.rewrite(satellite(kind, kind + "-master", address)) == satellite(
        kind, kind + "-master", kind + tail)
    assert container.rewrite(satellite(kind, kind + "-2", address)) == satellite(
        kind, kind + "-2", kind + "-2" + tail)


@pytest.mark.parametrize("address", ["192.0.2.1", "localhost.example.com", "127.0.0.11", "poller"])
def test_explicit_address_is_kept(container, address):
    text = satellite("poller", "poller-master", address)
    assert container.rewrite(text) == text


def test_only_the_satellites_are_rewritten(container):
    text = ("# define poller {\ndefine host{\n host_name poller-master\n address localhost\n}\n"
            "define arbiter {\n arbiter_name arbiter-master\n address localhost\n}\n")
    assert container.rewrite(text) == text
    mixed = container.rewrite(text + satellite("poller", "a", "localhost")
                              + satellite("broker", "b", "localhost") + text)
    assert mixed == text + satellite("poller", "a", "a") + satellite("broker", "b", "b") + text


def test_layout_of_the_object_does_not_matter(container):
    assert container.rewrite("define poller\n{\naddress localhost\npoller_name x ; one\n}\n") == (
        "define poller\n{\naddress x\npoller_name x ; one\n}\n")


def test_windows_line_ends_are_accepted(container):
    # The name kept its carriage return, the address was "poller-master^M^M"
    text = satellite("poller", "poller-master", "localhost", end="\r\n")
    assert container.rewrite(text) == satellite("poller", "poller-master", "poller")


def test_livestatus_listens_for_the_other_containers(container):
    module = "define module {\n module_name l\n host %s\n module_type %s\n}\n"
    for host in ("127.0.0.1", "localhost", "::1", "LocalHost"):
        assert container.rewrite(module % (host, "livestatus")) == module % (
            "0.0.0.0", "livestatus")
    assert container.rewrite((module % ("::1", "livestatus")).replace("\n", "\r\n")) == (
        module % ("0.0.0.0", "livestatus"))
    for text in (module % ("192.0.2.1", "livestatus"), module % ("127.0.0.1", "graphite")):
        assert container.rewrite(text) == text
    assert container.rewrite(module % ("::1", "livestatus"), SHINKEN_LIVESTATUS_HOST="::") == (
        module % ("::", "livestatus"))


def test_status_page_listens_for_the_other_containers(container):
    module = "define module {\n host %s\n module_type status_webui\n}\n"
    assert container.rewrite(module % "127.0.0.1") == module % "0.0.0.0"
    assert container.rewrite(module % "192.0.2.1") == module % "192.0.2.1"
    assert container.rewrite(module % "localhost", SHINKEN_STATUS_WEBUI_HOST="::1",
                             SHINKEN_LIVESTATUS_HOST="192.0.2.1") == module % "::1"
    # The module that the entrypoint adds follows the same rule
    container.run("true", SHINKEN_STATUS_WEBUI="1", SHINKEN_STATUS_WEBUI_HOST="192.0.2.2")
    assert "host            192.0.2.2\n" in (
        container.runtime / "modules" / "status-webui.cfg").read_text()


BROKER = "define broker {\n broker_name %s\n address %s\n%s}\n"


@pytest.mark.parametrize("before, after", [
    ("", "    modules    status-webui\n"),
    (" modules\n", " modules    status-webui\n"),
    (" modules   ; none\n", " modules    status-webui   ; none\n"),
    (" modules a, b ; status-webui\n", " modules a, b,status-webui ; status-webui\n"),
    (" modules status-webui, b\n", " modules status-webui, b\n"),
])
def test_status_page_is_added_to_the_local_brokers(container, before, after):
    # Not only to the file brokers/broker-master.cfg
    assert container.rewrite(BROKER % ("b2", "localhost", before), SHINKEN_STATUS_WEBUI="1") == (
        BROKER % ("b2", "b2", after))
    assert "status_webui" in (container.runtime / "modules" / "status-webui.cfg").read_text()


def test_status_page_is_not_added_elsewhere(container):
    text = BROKER % ("far", "192.0.2.1", " modules a\n")
    assert container.rewrite(text, SHINKEN_STATUS_WEBUI="1") == text
    assert container.rewrite(text, "brokers/broker-master.cfg", SHINKEN_STATUS_WEBUI="1") == (
        BROKER % ("far", "192.0.2.1", " modules a,status-webui\n"))
    local = BROKER % ("b2", "localhost", " modules a\n")
    assert container.rewrite(local) == local.replace("localhost", "b2")
    assert not (container.runtime / "modules").exists()


def test_existing_status_page_module_is_kept(container):
    container.rewrite("define module {\n module_name status-webui\n port 81\n}\n",
                      SHINKEN_STATUS_WEBUI="1")
    assert not (container.runtime / "modules" / "status-webui.cfg").exists()


def test_modules_dir_may_hold_special_characters(container):
    result = container.run("true", SHINKEN_MODULES_DIR=r"/opt/a#b&c\d")
    assert (result.returncode, result.stderr) == (0, "")
    assert (container.runtime / "shinken.cfg").read_text() == (
        "modules_dir=/opt/a#b&c\\d\ncfg_dir=objects\n")
    assert (container.runtime / "daemons" / "pollerd.ini").read_text() == (
        "[daemon]\nmodules_dir =/opt/a#b&c\\d\n")


@pytest.mark.parametrize("name", ["SHINKEN_CONTAINER_DNS", "SHINKEN_STATUS_WEBUI"])
def test_switches_accept_the_usual_words(container, name):
    changed = {"SHINKEN_CONTAINER_DNS": container.runtime / "shinken.cfg",
               "SHINKEN_STATUS_WEBUI": container.runtime / "modules" / "status-webui.cfg"}[name]
    for value in ("1", "true", "YES", "On", "0", "false", "No", "off", ""):
        shutil.rmtree(container.runtime, ignore_errors=True)
        result = container.run("true", **{name: value})
        assert (result.returncode, result.stderr) == (0, "")
        assert changed.exists() == (value.lower() in ("1", "true", "yes", "on")), value
    result = container.run("true", **{name: "enabled"})
    assert result.returncode == 2
    assert "invalid value %s=enabled" % name in result.stderr


@pytest.mark.parametrize("args, command", [
    ((), "shinken-arbiter -c {}/shinken.cfg"),
    (("arbiter", "-v"), "shinken-arbiter -c {}/shinken.cfg -v"),
    (("arbiter", "-n", "me", "-c", "/x.cfg"), "shinken-arbiter -n me -c /x.cfg"),
    (("arbiter", "--config=/x.cfg"), "shinken-arbiter --config=/x.cfg"),
    (("check",), "shinken-arbiter -v -c {}/shinken.cfg"),
    (("poller",), "shinken-poller -c {}/daemons/pollerd.ini"),
    (("poller", "--debugfile", "/tmp/x"), "shinken-poller -c {}/daemons/pollerd.ini "
                                          "--debugfile /tmp/x"),
])
def test_the_daemon_gets_its_file_unless_another_is_given(container, args, command):
    result = container.run(*args)
    assert result.stdout.strip() == command.format(container.runtime), result.stderr
    result = container.run(*args, SHINKEN_CONTAINER_DNS="0")
    assert result.stdout.strip() == command.format(container.etc), result.stderr


@pytest.mark.parametrize("role, name", [("arbiter", "shinken.cfg"), ("check", "shinken.cfg"),
                                        ("broker", "daemons/brokerd.ini")])
def test_missing_configuration_is_reported(container, role, name):
    shutil.rmtree(container.etc)
    container.etc.mkdir()
    result = container.run(role)
    assert result.returncode == 2
    assert result.stderr == "shinken-entrypoint: %s not found in %s: mount your configuration " \
                            "there\n" % (name, container.etc)
    # Not needed for this
    assert container.run(role, "--version").returncode == 0


def test_unknown_role_gives_the_list(container):
    result = container.run("poler")
    assert result.returncode == 127
    assert "unknown role or command 'poler'" in result.stderr
    for role in ("arbiter", *SATELLITES, "check", "shell"):
        assert role in result.stderr
    assert container.run("shell", "-c", "echo hello").stdout == "hello\n"
    assert container.run("cat", os.devnull).returncode == 0


def test_shipped_configuration(container):
    shutil.copytree(ROOT / "etc", container.etc, dirs_exist_ok=True)
    result = container.run("true", SHINKEN_STATUS_WEBUI="1")
    assert (result.returncode, result.stderr) == (0, "")
    diff = subprocess.run(["diff", "-r", str(container.etc), str(container.runtime)],
                          capture_output=True, text=True, check=False).stdout
    added = [line[2:].split(";")[0].split() for line in diff.splitlines() if line[0] == ">"]
    modules_dir = "/usr/local/lib/shinken/modules"
    # Livestatus, and the status page when it listens on a local address
    assert ["host", "0.0.0.0"] in added
    assert sorted(line for line in added if line[0] != "host") == sorted(
        [["address", role] for role in SATELLITES] + [["modules_dir=" + modules_dir]] * 6), diff
