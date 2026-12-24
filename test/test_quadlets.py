"""The quadlets of deploy/quadlet give valid podman commands."""

import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest

QUADLETS = Path(__file__).resolve().parents[1] / "deploy" / "quadlet"
ROLES = ("arbiter", "scheduler", "poller", "reactionner", "broker", "receiver")
# Where the distributions install the generator
GENERATORS = ("/usr/libexec/podman/quadlet", "/usr/lib/podman/quadlet")


@pytest.fixture(scope="module")
def units():
    """The podman command of each generated unit, by unit name."""
    generator = next((path for path in GENERATORS if os.path.exists(path)), None)
    if generator is None:
        pytest.skip("the quadlet generator is not installed")
    result = subprocess.run([generator, "-dryrun", "-user"], capture_output=True, text=True,
                            env={"QUADLET_UNIT_DIRS": str(QUADLETS)}, check=False)
    # A file with an unknown key is dropped with a message, the exit code may stay 0
    problems = [line for line in result.stderr.splitlines()
                if "Loading source unit file" not in line]
    assert (result.returncode, problems) == (0, [])
    commands = {}
    for line in result.stdout.splitlines():
        if line.startswith("---"):
            unit = line.strip("-").removesuffix(".service")
        elif line.startswith("ExecStart="):
            # Some versions write a space in an argument as systemd accepts it too: \x20
            commands[unit] = [re.sub(r"\\x([0-9a-f]{2})", lambda code: chr(int(code[1], 16)), arg)
                              for arg in shlex.split(line.partition("=")[2])]
    return commands


def options(command, name):
    """Values of an option, given as --name value or --name=value."""
    values = [arg.partition("=")[2] for arg in command if arg.startswith(name + "=")]
    return values + [command[i + 1] for i, arg in enumerate(command) if arg == name]


def test_a_service_is_generated_for_each_daemon(units):
    assert {"shinken-" + role for role in ROLES} <= set(units)


@pytest.mark.parametrize("role", ROLES)
def test_container_is_reachable_by_its_role(units, role):
    # The entrypoint replaces "localhost" by this name in the addresses
    assert options(units["shinken-" + role], "--network-alias") == [role]
    assert units["shinken-" + role][-1] == role


def test_poller_sysctl_is_one_argument(units):
    # Split on the space, podman refuses the command and no check ever runs
    assert options(units["shinken-poller"], "--sysctl") == [
        "net.ipv4.ping_group_range=10001 10001"]


def test_no_outgoing_connection_takes_the_port_of_livestatus(units):
    # A container does not have the value of the host: its own must reserve the port
    assert options(units["shinken-broker"], "--sysctl") == [
        "net.ipv4.ip_local_reserved_ports=50000"]


@pytest.mark.parametrize("role", ROLES)
def test_no_key_newer_than_the_documented_podman(role):
    # Podman 5.0 is the documented minimum. The generator installed here may be newer.
    newer = ("NetworkAlias", "StopTimeout", "Memory", "LogOpt", "HealthLogDestination")
    text = (QUADLETS / ("shinken-%s.container" % role)).read_text(encoding="utf-8")
    keys = {line.partition("=")[0] for line in text.splitlines()
            if "=" in line and not line.startswith("#")}
    assert keys.isdisjoint(newer)


@pytest.mark.parametrize("role", ROLES)
def test_container_is_read_only_and_limited(units, role):
    command = units["shinken-" + role]
    assert "--read-only" in command
    # The user of the image is not root: a tmpfs is 0755 root without this mode
    assert options(command, "--tmpfs") == ["/tmp:mode=1777", "/run/shinken:mode=1777"]
    assert options(command, "--memory") == ["4g"]
    # Up to 256 commands for each worker, each one with several processes
    limit = 8192 if role in ("poller", "reactionner") else 1024
    assert options(command, "--pids-limit") == [str(limit)]
    assert options(command, "--log-driver") == ["journald"]


@pytest.mark.parametrize("role", ROLES)
def test_selinux_lets_the_containers_share_their_files(units, role):
    # Otherwise each container has its own categories: the first one creates the shared
    # secret and the others cannot read it, nor a scheduler the retention of another one
    assert "label=level:s0" in options(units["shinken-" + role], "--security-opt")


@pytest.mark.parametrize("role", ROLES)
def test_apparmor_lets_a_container_stop(units, role):
    # As root, no-new-privileges and the profile of Podman forbid together the signals
    # inside a container: tini cannot stop the daemon, that saves nothing
    command = units["shinken-" + role]
    assert "--security-opt=no-new-privileges" in command
    assert "apparmor=unconfined" in options(command, "--security-opt")


@pytest.mark.parametrize("role", ROLES)
def test_systemd_leaves_the_time_of_a_clean_stop(units, role):
    text = (QUADLETS / ("shinken-%s.container" % role)).read_text(encoding="utf-8")
    systemd = int(text.partition("\nTimeoutStopSec=")[2].split()[0])
    assert options(units["shinken-" + role], "--stop-timeout") == ["60"]
    assert systemd > 60


@pytest.mark.parametrize("role", ROLES)
def test_systemd_never_gives_up(role):
    # By default a unit that starts 5 times in 10 seconds is "failed" for good: a
    # configuration repaired later would not bring the arbiter back
    text = (QUADLETS / ("shinken-%s.container" % role)).read_text(encoding="utf-8")
    service = text.partition("\n[Service]\n")[2]
    assert "\nRestart=always\n" in "\n" + service
    assert 5 * int(re.search(r"(?m)^RestartSec=(\d+)$", service).group(1)) > 10


def test_backup_page_names_the_volumes_of_the_quadlets():
    names = [re.search(r"(?m)^VolumeName=(\S+)$", path.read_text(encoding="utf-8")).group(1)
             for path in sorted(QUADLETS.glob("*.volume"))]
    page = (QUADLETS.parents[1] / "doc" / "exploitation" / "05-sauvegarde-restauration.md")
    row = re.search(r"(?m)^\| quadlets \|(.*)\|$", page.read_text(encoding="utf-8")).group(1)
    assert re.findall(r"`([^`]+)`", row) == names
    assert "systemd-shinken" not in page.read_text(encoding="utf-8")
