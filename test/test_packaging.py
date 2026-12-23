"""Native installation: units of systemd, account and directories."""

import configparser
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
UNITS = PACKAGING / "systemd"
SATELLITES = ("scheduler", "poller", "reactionner", "broker", "receiver")
ROLES = ("arbiter",) + SATELLITES
# They run the plugins, the notifications and the event handlers
LOOSE = ("poller", "reactionner")


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def unit(name):
    parser = configparser.RawConfigParser(strict=False)
    parser.optionxform = str
    parser.read(UNITS / name, encoding="utf-8")
    return parser


class TestUnits:

    @pytest.mark.parametrize("role", ROLES)
    def test_daemon_runs_in_the_foreground_as_shinken(self, role):
        service = unit("shinken-%s.service" % role)["Service"]
        config = "shinken.cfg" if role == "arbiter" else "daemons/%sd.ini" % role
        assert service["ExecStart"] == "/usr/bin/shinken-%s -c /etc/shinken/%s" % (role, config)
        assert service["Type"] == "exec"
        assert (service["User"], service["Group"]) == ("shinken", "shinken")
        # shinken-reload stops the arbiter with the exit code 0
        assert service["Restart"] == "always"
        # One directory for the six daemons: the first that stops must not remove it
        assert service["RuntimeDirectory"] == "shinken"
        assert service["RuntimeDirectoryPreserve"] == "yes"

    def test_arbiter_starts_after_the_other_daemons(self):
        text = (UNITS / "shinken-arbiter.service").read_text(encoding="utf-8")
        after = " ".join(re.findall(r"(?m)^After=(.*)$", text)).split()
        assert {"shinken-%s.service" % role for role in SATELLITES} <= set(after)
        for role in SATELLITES:
            assert "arbiter.service" not in read("packaging/systemd/shinken-%s.service" % role)

    @pytest.mark.parametrize("role", ROLES)
    def test_target_starts_and_stops_the_daemons(self, role):
        parser = unit("shinken-%s.service" % role)
        assert parser["Unit"]["PartOf"] == "shinken.target"
        assert "shinken.target" in parser["Install"]["WantedBy"].split()

    @pytest.mark.parametrize("role", ROLES)
    def test_sandbox(self, role):
        service = unit("shinken-%s.service" % role)["Service"]
        # Each one breaks a plugin: sudo and ping for the first ones (they imply
        # NoNewPrivileges), the checks of the local machine for the others
        sandbox = [name for name in service if re.match(
            r"SystemCall|Restrict|Protect|Private|Lock|MemoryDeny|Capability", name)]
        if role in LOOSE:
            assert service["NoNewPrivileges"] == "no"
            assert sandbox == []
        else:
            assert service["NoNewPrivileges"] == "yes"
            assert service["CapabilityBoundingSet"] == ""
            assert service["ProtectSystem"] == "strict"
            assert len(sandbox) > 10

    @pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="systemd is not installed")
    def test_systemd_accepts_the_units(self, tmp_path):
        # The commands are not installed here: the ones of the system replace them
        for path in UNITS.iterdir():
            text = path.read_text(encoding="utf-8")
            (tmp_path / path.name).write_text(
                re.sub(r"(?m)^ExecStart=\S+", "ExecStart=/bin/true", text), encoding="utf-8")
        done = subprocess.run(["systemd-analyze", "verify", "--man=no", *tmp_path.iterdir()],
                              capture_output=True, text=True, timeout=60)
        # The rest is about the units of this machine
        assert [line for line in done.stderr.splitlines() if "shinken" in line] == []
