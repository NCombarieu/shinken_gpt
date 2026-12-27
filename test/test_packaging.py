"""deb and rpm packages: what can be checked without building them.

integration/packages-lab.sh installs the real ones. Here, packaging/stage.sh runs
without the Python environment, which needs the network.
"""

import configparser
import gzip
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
SECRET_TEST = "if [ ! -e /etc/shinken/shared_secret ]; then\n"


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def unit(name):
    parser = configparser.RawConfigParser(strict=False)
    parser.optionxform = str
    parser.read(UNITS / name, encoding="utf-8")
    return parser


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    root = tmp_path_factory.mktemp("staged")
    subprocess.run([PACKAGING / "stage.sh", "--root", root, "--without-python",
                    "--plugins-dir", "/usr/lib64/nagios/plugins"], check=True, timeout=120)
    return root


def test_the_secrets_of_a_tree_in_use_are_not_packaged(tmp_path, staged):
    source, root = tmp_path / "source", tmp_path / "staged"
    shutil.copytree(ROOT, source, ignore=shutil.ignore_patterns(
        ".git", "__pycache__", ".tmp", ".*_cache"))
    for name in ("shared_secret", "certs/ca.key", "certs/ca.pem", "ssh_keys/id_ed25519",
                 "notify_by_xmpp.ini"):
        (source / "etc" / name).write_text("secret")
    root.mkdir()
    subprocess.run([source / "packaging/stage.sh", "--root", root, "--without-python",
                    "--plugins-dir", "/usr/lib64/nagios/plugins"], check=True, timeout=120)
    assert files_of(root) == files_of(staged)


def test_pings_of_the_rpm_run_without_privileges(tmp_path, staged):
    """EPEL lets root and the group nagios only run check_icmp: every host was DOWN."""
    assert "--without-check-icmp" in read("packaging/rpm/shinken.spec")
    subprocess.run([PACKAGING / "stage.sh", "--root", tmp_path, "--without-python",
                    "--without-check-icmp"], check=True, timeout=120)

    def lines(root):
        commands = root / "etc/shinken/commands"
        return [re.search(r"(?m)^ +command_line +(.*)$", (commands / name).read_text("utf-8"))[1]
                for name in ("check_host_alive.cfg", "check_ping.cfg")]

    start = "$NAGIOSPLUGINSDIR$/%s -H $HOSTADDRESS$ -w "
    icmp, ping = start % "check_icmp", start % "check_ping"
    assert lines(staged) == [icmp + "1000,100% -c 3000,100% -n 2",
                             icmp + "3000,100% -c 5000,100% -n 10"]
    assert lines(tmp_path) == [ping + "1000,100% -c 3000,100% -p 2",
                               ping + "3000,100% -c 5000,100% -p 5"]
    # Nor does a comment, or another command, send the administrator there
    for path in (tmp_path / "etc/shinken").rglob("*.cfg"):
        assert "check_icmp" not in path.read_text("utf-8"), path


def files_of(root):
    return {path.relative_to(root).as_posix() for path in root.rglob("*")
            if path.is_symlink() or not path.is_dir()}


def test_versions_are_the_same():
    version = re.search(r'(?m)^version = "(.*)"$', read("pyproject.toml")).group(1)
    assert re.match(r"shinken \((.*)-\d+\) ", read("debian/changelog")).group(1) == version
    spec = read("packaging/rpm/shinken.spec")
    assert re.search(r"(?m)^Version: +(\S+)$", spec).group(1) == version
    assert re.search(r"(?s)%changelog\n\*.*? - (\S+)-\d+\n", spec).group(1) == version


@pytest.mark.parametrize("files, pattern", [
    ("shinken/bin/__init__.py", r'(?m)^VERSION = "(.*)"$'),
    ("Containerfile", r"(?m)^ARG SHINKEN_VERSION=(.*)$"),
    ("compose.yaml", r"\$\{SHINKEN_VERSION:-(.*?)\}"),
    (".env.example", r"(?m)^SHINKEN_VERSION=(.*)$"),
    ("deploy/quadlet*/*.container", r"(?m)^Image=localhost/shinken:(.*)$"),
    ("integration/quadlet-lab.sh", r"(?m)^VERSION=(.*)$"),
    ("manpages/sources/*.rst", r"(?m)^:Version: +(.*)$"),
    ("manpages/manpages/*.8", r'(?m)^\.TH "\S+" "8" "\S+" "(.*?)" '),
])
def test_version_in_the_other_files(files, pattern):
    """The table of doc/dev/publier-une-version.md."""
    version = re.search(r'(?m)^version = "(.*)"$', read("pyproject.toml")).group(1)
    paths = list(ROOT.glob(files))
    assert paths
    for path in paths:
        assert set(re.findall(pattern, path.read_text(encoding="utf-8"))) == {version}, path


def test_version_of_the_image_in_the_examples():
    """A command with the tag of another version would not find the image."""
    version = re.search(r'(?m)^version = "(.*)"$', read("pyproject.toml")).group(1)
    paths = [ROOT / "Containerfile", *ROOT.glob("*.md"), *ROOT.glob("*.rst")]
    for name in ("deploy", "doc", "etc", "integration", "plugins-local"):
        paths += [path for path in (ROOT / name).rglob("*") if path.suffix in (".md", ".sh")]
    found = {(path.relative_to(ROOT).as_posix(), tag) for path in paths
             for tag in re.findall(r"localhost/shinken:(\d+\.[\w.]*\w)", path.read_text("utf-8"))}
    assert {tag for _path, tag in found} == {version}, found


def test_notes_for_packagers_name_every_command():
    notes = read("FOR_PACKAGERS")
    listed = re.search(r"et les commandes ([^.;]*)\.\n", notes).group(1)
    assert set(re.findall(r"shinken[\w-]*", listed)) == {
        path.name for path in (ROOT / "bin").glob("shinken*")}


def test_another_version_stops_the_build(tmp_path):
    done = subprocess.run([PACKAGING / "stage.sh", "--root", tmp_path, "--without-python",
                           "--version", "0.1"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 1
    assert "the package has the version 0.1" in done.stderr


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

    def test_memory_of_the_scheduler(self):
        """Without it, its memory grew sixfold in 32 reloads."""
        service = unit("shinken-scheduler.service")["Service"]
        assert service["Environment"] == "MALLOC_ARENA_MAX=2"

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


def test_no_library_beside_the_commands():
    # Python looks there first. The lab checks that nothing is left after the removal
    stage = read("packaging/stage.sh")
    assert '    rm -f "$venv"/bin/*.py\n' in stage.partition("pip --python")[2]


def test_account_is_the_same_in_the_rpm():
    # The scriptlet runs before the file is there
    line = re.search(r"(?m)^u shinken .*$", read("packaging/sysusers.d/shinken.conf")).group()
    assert line + "\nEOF\n" in read("packaging/rpm/shinken.spec")


def test_secret_is_created_once_and_never_replaced():
    for path in ("debian/shinken.postinst", "packaging/rpm/shinken.spec"):
        text = read(path)
        assert text.count("shinken-secret create") == 1, path
        assert re.search(re.escape(SECRET_TEST) + " +shinken-secret create "
                         "--file /etc/shinken/shared_secret --group shinken ", text), path
    # Only the purge of the deb package removes it, with the state of the daemons
    for path in ("packaging/rpm/shinken.spec", "debian/shinken.preinst", "debian/shinken.prerm",
                 "debian/shinken.postinst"):
        assert "rm " not in read(path), path
    before_purge, purge = read("debian/shinken.postrm").split('if [ "$1" = purge ]; then\n')
    assert "rm " not in before_purge
    assert "/etc/shinken/shared_secret" in purge.partition("\nfi\n")[0]


class TestStagedFiles:

    def test_each_file_is_in_one_package(self, staged):
        owners = {}
        for listing in (ROOT / "debian").glob("*.install"):
            for path in listing.read_text(encoding="utf-8").split():
                target = staged / path
                assert target.exists() or target.is_symlink(), "%s: %s" % (listing.name, path)
                found = {path} if not target.is_dir() else {
                    "%s/%s" % (path, name) for name in files_of(target)}
                for name in found:
                    owners.setdefault(name, []).append(listing.name)
        assert files_of(staged) == set(owners)
        assert {name: packages for name, packages in owners.items() if len(packages) > 1} == {}

    def test_commands_of_the_wheel_are_in_the_packages(self, staged):
        commands = {path.name for path in (ROOT / "bin").glob("shinken*")}
        assert {path.name for path in (staged / "usr/bin").iterdir()} == commands
        for name in commands:
            # SELinux would keep the daemons in the domain of systemd with a link to /usr/lib
            path = staged / "usr/bin" / name
            assert path.is_file() and not path.is_symlink()
            assert path.stat().st_mode & 0o777 == 0o755
            first, rest = path.read_text(encoding="utf-8").split("\n", 1)
            assert first == "#!/usr/lib/shinken/venv/bin/python3 -P"
            assert rest == read("bin/" + name).split("\n", 1)[1]

    def test_neither_secret_nor_example_module(self, staged):
        names = files_of(staged)
        assert not [name for name in names if "dummy_" in name or "__pycache__" in name]
        assert not [name for name in names if name.endswith((".key", ".pem", "shared_secret"))]
        assert (staged / "usr/lib/shinken/modules/livestatus/module.py").is_file()

    def test_paths_are_the_ones_of_the_packages(self, staged):
        etc = staged / "etc/shinken"
        for path in [etc / "shinken.cfg", *(etc / "daemons").iterdir()]:
            assert re.findall(r"(?m)^modules_dir ?=(.*)$", path.read_text(encoding="utf-8")) == [
                "/usr/lib/shinken/modules"], path.name
        macros = (etc / "resource.d/paths.cfg").read_text(encoding="utf-8")
        assert "\n$PLUGINSDIR$=/usr/lib/shinken/libexec\n" in macros
        assert "\n$NAGIOSPLUGINSDIR$=/usr/lib64/nagios/plugins\n" in macros
        # No name of a container, and no page open to the network
        active = "\n".join(line for path in etc.rglob("*") if path.is_file()
                           for line in path.read_text(encoding="utf-8").splitlines()
                           if not re.match(r"\s*[#;]", line))
        assert "!broker!" not in active
        assert not re.search(r"(?m)^\s*host\s+0\.0\.0\.0", active)

    def test_scripts_use_the_python_of_the_packages(self, staged):
        scripts = set()
        for path in (staged / "usr/lib/shinken").rglob("*"):
            if path.is_file() and path.stat().st_mode & 0o111:
                assert path.stat().st_mode & 0o777 == 0o755, path
                first = path.read_text(encoding="utf-8").splitlines()[0]
                assert first in ("#!/bin/sh", "#!/usr/lib/shinken/venv/bin/python3"), path
                scripts.add(path.name)
        assert scripts >= {path.name for path in (ROOT / "libexec").rglob("*.py")}

    def test_manual_pages(self, staged):
        for role in ROLES:
            with gzip.open(staged / ("usr/share/man/man8/shinken-%s.8.gz" % role), "rt") as page:
                assert "shinken-" + role in page.read()

    def test_rpm_lists(self, staged):
        def listing(package):
            with open(ROOT / "debian" / (package + ".install"), "rb") as content:
                return subprocess.run([PACKAGING / "rpm/file-list.sh", staged], stdin=content,
                                      check=True, capture_output=True, text=True,
                                      timeout=60).stdout.splitlines()

        arbiter = listing("shinken-arbiter")
        assert '%config(noreplace) "/etc/shinken/shinken.cfg"' in arbiter
        assert '%dir "/etc/shinken/hosts"' in arbiter
        assert '"/usr/bin/shinken-arbiter"' in arbiter
        assert not [line for line in arbiter
                    if line.startswith('"/etc') or "config" in line and '"/etc' not in line]
        # Their owner and mode are in the spec file
        spec = read("packaging/rpm/shinken.spec")
        for path in ("/etc/shinken/certs", "/var/lib/shinken", "/var/log/shinken"):
            assert '%%dir "%s"' % path not in listing("shinken")
            assert re.search(r"(?m)^%%dir %%attr\(.*\) %s$" % path, spec), path
