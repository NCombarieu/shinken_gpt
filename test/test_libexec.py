#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The scripts of libexec: help, optional modules, passwords and mapping files."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIBEXEC = ROOT / "libexec"
SCRIPTS = sorted(path.relative_to(LIBEXEC).as_posix() for path in LIBEXEC.rglob("*.py"))

# What the scripts write in the list of the processes
RECORDER = """#!%s
import json, os, sys
with open(os.path.join(os.path.dirname(__file__), "commands"), "a") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
if "listhost" in sys.argv:
    print("CHECK_ESX3 OK - 2/2 hosts up: esx1.example.com(UP), esx2.example.com(UP) | x=1")
elif "esx1.example.com" in sys.argv:
    print("CHECK_ESX3 OK - 2/2 VMs up: VM1(UP), vm2(UP) | x=1")
else:
    print("CRITICAL - There are no VMs.")
"""

XENAPI = """
import os
class Failure(Exception):
    pass
class Session:
    def __init__(self, url):
        self.xenapi = self
    def login_with_password(self, user, password):
        with open(os.environ["RECORD"], "w") as handle:
            handle.write("%s %s" % (user, password))
        raise Failure("stop")
"""


@pytest.fixture
def run(tmp_path):
    """Run a script, without the optional modules that this machine maybe has."""
    modules = tmp_path / "modules"
    modules.mkdir()
    for name in ("libvirt", "XenAPI", "netsnmp", "xmpp"):
        (modules / (name + ".py")).write_text("raise ImportError('not installed')\n")

    def _run(script, *args, code=0, **env):
        result = subprocess.run(
            [sys.executable, str(LIBEXEC / script), *map(str, args)], cwd=str(tmp_path),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=50,
            env=dict(os.environ, PYTHONPATH="%s:%s" % (modules, ROOT), **env))
        assert "Traceback" not in result.stdout, result.stdout
        assert result.returncode == code, result.stdout
        return result.stdout
    return _run


@pytest.mark.parametrize("script", SCRIPTS)
def test_help(run, script):
    assert "--help" in run(script, "--help")


@pytest.mark.parametrize("script, args, module", [
    ("link_libvirt_host_vm.py", ["-u", "qemu:///system"], "libvirt"),
    ("link_xen_host_vm.py", ["-u", "root", "-p", "x", "-x", "192.0.2.1"], "XenAPI"),
    ("discovery/cluster_discovery_runner.py", ["-H", "srv", "-O", "linux"], "netsnmp"),
    ("discovery/fs_discovery_runner.py", ["-H", "srv", "-O", "linux", "-m", "tags"], "netsnmp"),
])
def test_optional_module(run, script, args, module):
    assert "python module %s is required" % module in run(script, *args, code=2)


def test_discovery_runners_errors(run, tmp_path):
    (tmp_path / "modules" / "netsnmp.py").write_text("")
    assert "Unknown os" in run("discovery/cluster_discovery_runner.py", "-H", "srv", "-O", "beos",
                               code=2)
    assert "Unknown vendor" in run("discovery/SAN_discover_runner.py", "-t", "192.0.2.1",
                                   "-v", "other", code=2)
    # The tool is not there, and its argument is not for a shell
    output = run("discovery/SAN_discover_runner.py", "-t", "192.0.2.1;touch canary",
                 "-v", "example", code=2)
    assert "Error in launching command" in output
    (tmp_path / "scan.xml").write_text("<nmaprun><host>")
    assert "Error opening file" in run("discovery/nmap_discovery_runner.py",
                                       "-s", tmp_path / "scan.xml", code=2)


def test_nmap_command(run, tmp_path):
    """The targets are arguments, never commands."""
    (tmp_path / "bin").mkdir()
    sudo = tmp_path / "bin" / "sudo"
    sudo.write_text(RECORDER % sys.executable)
    sudo.chmod(0o755)
    path = "%s:%s" % (tmp_path / "bin", os.environ["PATH"])
    run("discovery/nmap_discovery_runner.py", "-t", "192.0.2.0/24 srv;touch canary",
        "--min-rate", "10", "192.0.2.9", PATH=path, code=2)
    command, = (tmp_path / "bin" / "commands").read_text().splitlines()
    assert json.loads(command)[:-1] == [
        "nmap", "192.0.2.0/24", "srv;touch", "canary", "192.0.2.9", "-sU", "-sS",
        "--min-rate", "10", "--max-retries", "0", "-T4", "-O", "-oX"]
    assert not (tmp_path / "canary").exists()
    # Without sudo
    assert "Error in launching command" in run(
        "discovery/nmap_discovery_runner.py", "-t", "srv", PATH=str(tmp_path), code=2)


SMBCLIENT = """#!%s
import os, sys
with open(os.environ["RECORD"], "w") as handle:
    handle.write("%%r %%s" %% (sys.argv[1:], os.environ.get("PASSWD")))
print("Disk|docs|\\nPrinter|hp|")
"""


def test_password_of_the_windows_shares(run, tmp_path):
    """Nobody else sees it: neither in the processes, nor in the messages."""
    (tmp_path / "bin").mkdir()
    smbclient = tmp_path / "bin" / "smbclient"
    smbclient.write_text(SMBCLIENT % sys.executable)
    smbclient.chmod(0o755)
    (tmp_path / "password").write_text("s%cret pw\n")
    record = tmp_path / "record"
    script = "discovery/windows_shares_discovery_runner.py"
    args = [script, "-d", "-H", "srv", "-u", "LAB\\bob"]
    env = {"PATH": "%s:%s" % (tmp_path / "bin", os.environ["PATH"]), "RECORD": str(record),
           "PASSWD": "mine"}
    for options, more in ((["-p", "s%cret pw"], {"SHINKEN_SMB_PASSWORD": "x"}),
                          (["--password-file", tmp_path / "password"], {}),
                          ([], {"SHINKEN_SMB_PASSWORD": "s%cret pw"})):
        output = run(*args, *options, **env, **more)
        assert record.read_text() == "%r s%%cret pw" % (
            ["--user", "LAB\\bob", "--grepable", "-L", "srv"],)
        assert "cret" not in output
        assert "srv::_shares=docs\n" in output
    # As a guest, without a question
    run(script, "-H", "srv", **env)
    assert record.read_text() == "['--user', 'guest%', '--grepable', '-L', 'srv'] None"
    assert "Error reading the password file" in run(*args, "--password-file", "absent", code=2)
    smbclient.unlink()
    env["PATH"] = str(tmp_path / "bin")
    output = run(*args, "-p", "s%cret pw", code=2, **env)
    assert "Error in launching command" in output
    assert "cret" not in output


# ----------------------------------------------------------------------
# Passwords
# ----------------------------------------------------------------------
@pytest.mark.parametrize("script, args", [
    ("dump_vmware_hosts.py", ["--vm", "-o", "out"]),
    ("link_vmware_host_vm.py", ["-o", "out"]),
    ("discovery/vmware_discovery_runner.py", []),
])
def test_vmware_password(run, tmp_path, script, args):
    check = tmp_path / "check_esx3.pl"
    check.write_text(RECORDER % sys.executable)
    check.chmod(0o755)
    args = args + ["-x", check, "-V", "vcenter.example.com", "-r", "lower|nofqdn"]
    commands = tmp_path / "commands"

    output = run(script, *args, "-f", "/etc/vmware.auth")
    launched = [json.loads(line) for line in commands.read_text().splitlines()]
    assert len(launched) == 3
    for command in launched:
        assert command[command.index("-f") + 1] == "/etc/vmware.auth"
        assert "-p" not in command and "-u" not in command
    if "runner" in script:
        assert "vm1::esxhost=esx1" in output
    elif "link" in script:
        assert json.loads((tmp_path / "out").read_text()) == [
            [["host", "esx1"], ["host", "vm1"]], [["host", "esx1"], ["host", "vm2"]]]
    else:
        assert (tmp_path / "out").read_text() == "vm1\nvm2\n"

    # As before. The output of a runner goes in the log of the discovery
    commands.unlink()
    output = run(script, *args, "-u", "admin", "-p", "s3cr3t")
    assert "s3cr3t" not in output
    for line in commands.read_text().splitlines():
        command = json.loads(line)
        assert command[command.index("-u"):][:4] == ["-u", "admin", "-p", "s3cr3t"]
    assert "missing -p" in run(script, *args, "-u", "admin", code=2)


def test_xen_password(run, tmp_path):
    (tmp_path / "modules" / "XenAPI.py").write_text(XENAPI)
    (tmp_path / "password").write_text("from file\n")
    record = tmp_path / "record"
    args = ["link_xen_host_vm.py", "-u", "root", "-x", "192.0.2.1", "-o", tmp_path / "out"]
    for options, env, expected in (
            (["--password-file", tmp_path / "password"], {}, "root from file"),
            ([], {"SHINKEN_XEN_PASSWORD": "from env"}, "root from env"),
            (["-p", "from option"], {"SHINKEN_XEN_PASSWORD": "from env"}, "root from option")):
        run(*args, *options, RECORD=str(record), **env)
        assert record.read_text() == expected
    assert "missing --password-file" in run(*args, code=2)
    assert "Error reading the password file" in run(*args, "--password-file", "absent", code=1)


# ----------------------------------------------------------------------
# external_mapping.py
# ----------------------------------------------------------------------
def test_external_mapping(run, tmp_path):
    source, output = tmp_path / "flat", tmp_path / "out.json"
    source.write_text("# comment\n\nhost1:vm1\n   \n  # another\n host1 : vm é \n\n",
                      encoding="utf-8")
    run("external_mapping.py", "-i", source, "-o", output)
    expected = [[["host", "host1"], ["host", "vm1"]], [["host", "host1"], ["host", "vm é"]]]
    assert json.loads(output.read_text()) == expected
    assert sorted(path.name for path in tmp_path.iterdir()) == ["flat", "modules", "out.json"]

    assert "Nothing to do" in run("external_mapping.py", "-i", source, "-o", output)

    # An error does not touch the last good file
    for line in ("host1", "host1:", ":vm1", ":"):
        source.write_text("host1:vm1\n\n%s\n" % line)
        os.utime(output, (1, 1))
        assert "line 3: expected parent:child" in run(
            "external_mapping.py", "-i", source, "-o", output, code=2)
        assert json.loads(output.read_text()) == expected

    source.write_text("a:b\n")
    os.utime(output, (1, 1))
    run("external_mapping.py", "-i", source, "-o", output, "-t", "service")
    assert json.loads(output.read_text()) == [[["service", "a"], ["service", "b"]]]
    source.unlink()
    assert "Error: " in run("external_mapping.py", "-i", source, "-o", output, code=2)
    assert "must be host or service" in run("external_mapping.py", "-t", "x", code=2)
