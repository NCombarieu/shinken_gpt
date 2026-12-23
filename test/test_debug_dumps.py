"""Dumps written by the scheduler on SIGUSR2, and by a refused configuration."""

import json
import os
import pickle
import stat
import tempfile

import pytest
import shinken_test

from shinken.safepickle import SafeUnpickler


@pytest.fixture
def scheduler(tmp_path, monkeypatch):
    """A scheduler with the configuration it receives from the arbiter."""
    legacy = shinken_test.ShinkenTest("setUp")
    legacy.setUp()
    legacy.scheduler_loop(1, [])
    realm_conf, = (conf for realm in legacy.conf.realms for conf in realm.confs.values())
    legacy.sched.conf = SafeUnpickler.loads(pickle.dumps(realm_conf))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old_umask = os.umask(0o022)
    yield legacy.sched
    os.umask(old_umask)


def only_dump(directory):
    path, = directory.iterdir()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # Not guessable from the current time
    assert not path.name.rpartition("-")[2].isdigit()
    return path.read_text(encoding="utf-8")


def test_dump_of_the_configuration(scheduler, tmp_path, caplog):
    scheduler.dump_config()
    header, _, content = only_dump(tmp_path).partition("\n")
    assert header.startswith("Scheduler config DUMP at ")
    dump = json.loads(content)
    names = [host["host_name"] for host in dump["hosts"]]
    assert "test_host_0" in names and names == sorted(names)
    assert "Error in writing" not in caplog.text


def test_dump_of_the_objects(scheduler, tmp_path, caplog):
    scheduler.dump_objects()
    lines = only_dump(tmp_path).splitlines()
    assert lines[0].startswith("Scheduler DUMP at ")
    assert any(line.startswith("CHECK: ") for line in lines)
    assert any(line.startswith("BROK: ") for line in lines)
    assert "Error in writing" not in caplog.text


def test_dump_of_a_configuration_in_a_new_file(scheduler, tmp_path):
    scheduler.conf.dump()
    assert json.loads(only_dump(tmp_path))["hosts"]
