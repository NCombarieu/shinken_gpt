"""The containers share a secret without any manual step."""

import configparser
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("scheduler", "poller", "reactionner", "broker", "receiver", "arbiter")


@pytest.fixture
def container(tmp_path, monkeypatch):
    """Environment of the entrypoint, with daemons that show the secret they would use."""
    for name in ("bin", "data", "etc/daemons"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "etc" / "shinken.cfg").touch()
    for role in ROLES:
        (tmp_path / "etc" / "daemons" / ("%sd.ini" % role)).touch()
        daemon = tmp_path / "bin" / ("shinken-%s" % role)
        daemon.write_text('#!/bin/sh\necho "$SHINKEN_SHARED_SECRET_FILE"\n'
                          'cat "$SHINKEN_SHARED_SECRET_FILE"\n')
        daemon.chmod(0o755)
    (tmp_path / "bin" / "shinken-secret").symlink_to(ROOT / "bin" / "shinken-secret")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=os.pathsep)
    monkeypatch.setenv("SHINKEN_CONFIG", str(tmp_path / "etc"))
    monkeypatch.setenv("SHINKEN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SHINKEN_SHARED_SECRET_FILE", raising=False)
    monkeypatch.delenv("SHINKEN_CONTAINER_DNS", raising=False)
    return tmp_path


def start(*args):
    return subprocess.Popen(["sh", str(ROOT / "containers" / "entrypoint.sh"), *args],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def test_six_containers_started_together_get_the_same_secret(container):
    outputs = {start_.communicate(timeout=50)[0]
               for start_ in [start(role) for role in ROLES]}
    secret = (container / "data" / "shared_secret").read_text()
    lines = {line for output in outputs for line in output.splitlines()}
    messages = {line for line in lines if line.startswith("shared secret ")}
    assert lines - messages == {str(container / "data" / "shared_secret"), secret.strip()}
    assert os.listdir(container / "data") == ["shared_secret"]


@pytest.mark.parametrize("where", ["variable", "configuration"])
def test_given_secret_is_used_and_nothing_is_created(container, monkeypatch, where):
    given = container / "etc" / "shared_secret"
    if where == "variable":
        given = container / "podman-secret"
        monkeypatch.setenv("SHINKEN_SHARED_SECRET_FILE", str(given))
    given.write_text("given-secret\n")
    assert start("poller").communicate(timeout=50)[0].splitlines() == [str(given), "given-secret"]
    assert os.listdir(container / "data") == []


def test_check_does_not_ask_for_a_secret(container, monkeypatch):
    # The first daemon creates it: the check has another file meanwhile
    (container / "tmp").mkdir()
    monkeypatch.setenv("TMPDIR", str(container / "tmp"))
    path, secret = start("check").communicate(timeout=50)[0].splitlines()
    assert os.path.dirname(path) == str(container / "tmp")
    assert secret
    assert os.listdir(container / "data") == []
    # Afterwards, it reads the one of the daemons
    start("poller").communicate(timeout=50)
    created = container / "data" / "shared_secret"
    assert start("check").communicate(timeout=50)[0].splitlines()[-2:] == [
        str(created), created.read_text().strip()]


def test_container_stops_when_the_secret_cannot_be_created(container):
    (container / "data").rmdir()
    entrypoint = start("poller")
    assert "cannot create" in entrypoint.communicate(timeout=50)[0]
    assert entrypoint.returncode == 1


def is_ignored(path, patterns):
    """Whether the patterns of .containerignore exclude the path (the last match wins)."""
    ignored = False
    for pattern in patterns:
        regex = re.escape(pattern.lstrip("!")).replace(r"\*\*/", "(.*/)?").replace(r"\*", "[^/]*")
        if re.fullmatch(regex + "(/.*)?", path):
            ignored = not pattern.startswith("!")
    return ignored


def test_the_image_receives_all_the_code():
    lines = (ROOT / ".containerignore").read_text().splitlines()
    patterns = [line for line in lines if line and not line.startswith("#")]
    setup = configparser.ConfigParser()
    setup.read(ROOT / "setup.cfg")
    needed = setup["options"]["scripts"].split()
    for folder in ("shinken", "modules", "libexec", "cli", "containers"):
        needed += [str(path.relative_to(ROOT)) for path in (ROOT / folder).rglob("*")
                   if path.is_file() and "__pycache__" not in path.parts
                   # Examples for the developers of modules
                   and not path.relative_to(ROOT / folder).parts[0].startswith("dummy_")]
    # A module added later must not disappear from the image because of its name
    needed += ["shinken/misc/secretstore.py", "modules/vault/secrets.py"]
    assert "bin/shinken-secret" in needed
    assert [path for path in needed if is_ignored(path, patterns)] == []
    assert is_ignored("modules/dummy_poller/module.py", patterns)


@pytest.mark.parametrize("path", [
    "etc/shared_secret", "shared_secret", "modules/shared_secret", "etc/resource.d/secrets.cfg",
    "etc/certs/server.pem", "etc/notify_by_xmpp.ini", "bin/server.key", "db.secret", "secrets/smtp",
    ".env"])
def test_the_image_receives_no_secret(path):
    lines = (ROOT / ".containerignore").read_text().splitlines()
    assert is_ignored(path, [line for line in lines if line and not line.startswith("#")])
