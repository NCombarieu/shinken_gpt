#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The scripts of libexec."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIBEXEC = ROOT / "libexec"
SCRIPTS = sorted(path.relative_to(LIBEXEC).as_posix() for path in LIBEXEC.rglob("*.py"))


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
