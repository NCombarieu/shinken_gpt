#!/usr/bin/env python
"""The documentation says what the code does.

The links lead somewhere, the reference pages are up to date, and an option that they
call useless is not read. These tests read the files of the repository only: they do not
need the network.
"""

import ast
import functools
import os
import pwd
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "doc" / "tools"

sys.path.insert(0, str(TOOLS))

import check_links  # noqa: E402
import gen_reference  # noqa: E402
import reference_texts as texts  # noqa: E402

from shinken.daemon import Daemon  # noqa: E402
from shinken.objects.config import Config  # noqa: E402

# An option documented as useless, but whose name is somewhere in the code: the files that
# have it, and why the option is useless anyway. A new file is a new reader: either the
# option is now useful, and its text must say so, or the file is added here.
KNOWN_USES = {
    # shinken.cfg: a daemon reads it in its own .ini file
    "graceful_enabled": {
        "shinken/daemon.py", "shinken/satellite.py", "daemons/brokerdaemon.py",
        "daemons/receiverdaemon.py", "daemons/schedulerdaemon.py"},
    # shinken.cfg and .ini: it is read in the declaration of a daemon
    "hard_ssl_name_check": {
        "shinken/daemon.py", "shinken/satellite.py", "shinken/scheduler.py",
        "daemons/brokerdaemon.py", "objects/satellitelink.py", "objects/arbiterlink.py",
        "objects/schedulerlink.py"},
    # Given to the HTTP server, that does not use it
    "http_backend": {"shinken/daemon.py", "daemons/arbiterdaemon.py"},
    # .ini: it is read in the declaration of a daemon
    "spare": {
        "livestatus/mapping.py", "daemons/arbiterdaemon.py", "shinken/dispatcher.py",
        "objects/config.py", "objects/realm.py", "shinken/util.py"},
    # The flag of a change made by an external command, that nothing sets, and a value that
    # is always 0
    "failure_prediction_enabled": {"misc/common.py", "shinken/scheduler.py"},
    # Copied from the hostextinfo to the host, where nothing reads it
    "vrml_image": {"objects/hostextinfo.py"},
    # Changed by duplicate_foreach, then nothing reads it
    "aggregation": {"objects/service.py"},
    # The options below are only read for some of the daemons
    "manage_arbiters": {
        "daemons/arbiterdaemon.py", "shinken/dispatcher.py", "objects/config.py"},
    "manage_sub_realms": {"objects/realm.py"},
    "passive": {"objects/satellitelink.py", "shinken/satellite.py", "shinken/scheduler.py"},
    "polling_interval": {"shinken/satellite.py"},
    "use_timezone": {
        "daemons/brokerdaemon.py", "daemons/receiverdaemon.py", "daemons/schedulerdaemon.py",
        "objects/config.py", "shinken/satellite.py"},
    # The realm of the other daemons and of the hosts
    "realm": {
        "livestatus/mapping.py", "status_webui/module.py", "daemons/arbiterdaemon.py",
        "misc/regenerator.py", "objects/brokerlink.py", "objects/config.py", "objects/host.py",
        "objects/hostgroup.py", "objects/pollerlink.py", "objects/reactionnerlink.py",
        "objects/realm.py", "objects/receiverlink.py", "objects/satellitelink.py",
        "objects/schedulerlink.py"},
}

# Read under a name that the code builds: "%s_checks_enabled" % "maintenance"
BUILT_NAMES = {"maintenance_checks_enabled", "maintenance_retry_interval"}


def python_programs():
    for top in ("shinken", "modules", "bin", "cli", "libexec"):
        for path in sorted((ROOT / top).rglob("*")):
            if not path.is_file():
                continue
            if path.suffix == ".py":
                yield path, path.read_text(encoding="utf-8")
            elif not path.suffix:
                text = path.read_bytes().decode("utf-8", "replace")
                if re.match(r"#!.*python", text):
                    yield path, text


def is_definition(node):
    """Tell whether a node is a dict of properties: it names the options, it reads none."""
    return isinstance(node, ast.Dict) and any(
        isinstance(value, ast.Call) and getattr(value.func, "id", "").endswith("Prop")
        for value in node.values)


@functools.lru_cache(maxsize=None)
def uses():
    """Return the files that have each name, as an attribute that is read or as a string."""
    found = {}

    def visit(node, where):
        if is_definition(node):
            return
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            found.setdefault(node.attr, set()).add(where)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.setdefault(node.value, set()).add(where)
        for child in ast.iter_child_nodes(node):
            visit(child, where)

    for path, text in python_programs():
        visit(ast.parse(text), "%s/%s" % (path.parent.name, path.name))
    return found


def readers(name, prop=None):
    """Return the files that read an option, also under the name given to the objects."""
    names = {name}
    if prop is not None:
        names |= {other for _, other in prop.class_inherit if other}
    return set().union(*(uses().get(one, set()) for one in names))


def run(*args):
    """Run a Python program and return its exit code, its output and its errors."""
    environ = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    result = subprocess.run([sys.executable, *map(str, args)], env=environ,
                            capture_output=True, encoding="utf-8", timeout=60)
    return result.returncode, result.stdout, result.stderr


# ------------------------------------------------------------------------- the two tools

def test_links():
    assert run(TOOLS / "check_links.py") == (0, "0 problem(s)\n", "")


def test_reference_is_up_to_date():
    assert run(TOOLS / "gen_reference.py", "--check") == (0, "", "")


def test_reference_does_not_depend_on_the_account():
    # The default user, group and host name of the code come from the machine
    code = (
        "import collections, grp, os, pwd, runpy, socket, sys\n"
        "User = collections.namedtuple('User', 'pw_name pw_uid pw_gid')\n"
        "Group = collections.namedtuple('Group', 'gr_name gr_gid')\n"
        "pwd.getpwuid = lambda uid: User('somebody', 4242, 4242)\n"
        "grp.getgrgid = lambda gid: Group('someone', 4242)\n"
        "os.getuid = os.getgid = lambda: 4242\n"
        "socket.gethostname = lambda: 'other.example.com'\n"
        "sys.argv = [sys.argv[1], '--check']\n"
        "sys.path.insert(0, os.path.dirname(sys.argv[0]))\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n")
    assert run("-c", code, TOOLS / "gen_reference.py") == (0, "", "")


def test_reference_does_not_name_the_machine():
    names = {socket.gethostname(), pwd.getpwuid(os.getuid()).pw_name} - {"root", "shinken"}
    for name, page in gen_reference.build_pages().items():
        for value in names:
            assert "`%s`" % value not in page, name


def test_a_stale_page_is_found(monkeypatch, tmp_path, capsys):
    for name, page in gen_reference.build_pages().items():
        (tmp_path / name).write_text(page, encoding="utf-8")
    monkeypatch.setattr(gen_reference, "OUT_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["gen_reference.py", "--check"])
    assert gen_reference.main() == 0

    with open(tmp_path / "macros.md", "a", encoding="utf-8") as page:
        page.write("changed\n")
    (tmp_path / "objet-gone.md").write_text("old\n", encoding="utf-8")
    assert gen_reference.main() == 1
    assert capsys.readouterr().out.startswith("Stale reference pages: objet-gone.md, macros.md.")
    # --check writes nothing
    assert (tmp_path / "macros.md").read_text(encoding="utf-8").endswith("changed\n")
    assert (tmp_path / "objet-gone.md").exists()

    monkeypatch.setattr(sys, "argv", ["gen_reference.py"])
    assert gen_reference.main() == 0
    assert not (tmp_path / "objet-gone.md").exists()
    monkeypatch.setattr(sys, "argv", ["gen_reference.py", "--check"])
    assert gen_reference.main() == 0


def test_a_broken_link_is_found(tmp_path, monkeypatch, capsys):
    (tmp_path / "doc").mkdir()
    (tmp_path / "doc" / "a.md").write_text(
        "# Titre\n\n[bon](a.md#titre) [ancre](a.md#rien) [page](b.md)\n", encoding="utf-8")
    monkeypatch.setattr(check_links, "ROOT", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["check_links.py"])
    assert check_links.main() == 1
    assert capsys.readouterr().out.splitlines() == [
        "doc/a.md:3: missing anchor #rien in doc/a.md", "doc/a.md:3: missing target doc/b.md",
        "2 problem(s)"]


def test_a_name_without_a_text_is_refused(monkeypatch):
    monkeypatch.delitem(texts.CONFIG_DESCRIPTIONS, "interval_length")
    with pytest.raises(gen_reference.ReferenceError, match="no text .* interval_length"):
        gen_reference.build_pages()


def test_a_text_without_its_name_is_refused(monkeypatch):
    monkeypatch.setitem(texts.DESCRIPTIONS, "gone_directive", "Ne fait plus rien.")
    with pytest.raises(gen_reference.ReferenceError, match="gone_directive"):
        gen_reference.build_pages()


# --------------------------------------------------------- what is said to have no effect

@pytest.mark.parametrize("name", sorted(texts.UNREAD_CONFIG))
def test_directive_of_shinken_cfg_is_unread(name):
    # "shinken-arbiter -v" names it
    assert not Config.properties[name].managed
    found = readers(name, Config.properties[name])
    assert found - KNOWN_USES.get(name, set()) == set()


@pytest.mark.parametrize("obj_type, name", sorted(
    (obj_type, name) for obj_type, names in texts.UNREAD.items() for name in names))
def test_directive_of_an_object_is_unread(obj_type, name):
    assert readers(name) - KNOWN_USES.get(name, set()) == set()


@pytest.mark.parametrize("name", sorted(texts.UNREAD_INI))
def test_option_of_an_ini_file_is_unread(name):
    assert not Daemon.properties[name].managed
    assert readers(name) - KNOWN_USES.get(name, set()) == set()


def test_known_uses_are_still_true():
    unread = set(texts.UNREAD_CONFIG) | set(texts.UNREAD_INI) | set().union(
        *texts.UNREAD.values())
    assert set(KNOWN_USES) - unread == set()
    for name, files in KNOWN_USES.items():
        assert files - uses().get(name, set()) == set(), name


# -------------------------------------------------------------- what is said to be useful

def test_directives_of_shinken_cfg_are_read():
    assert [name for name in sorted(texts.CONFIG_DESCRIPTIONS)
            if not readers(name, Config.properties[name])] == []


@pytest.mark.parametrize("obj_type", [obj_type for obj_type, _ in texts.OBJECTS])
def test_directives_of_an_object_are_read(obj_type):
    cls = Config.types_creations[obj_type][0]
    # address0 to address31 are macros, whose names are built
    names = {name for name in gen_reference.documented(cls)
             if not re.fullmatch(r"address\d+", name)}
    names -= texts.UNREAD.get(obj_type, set()) | BUILT_NAMES
    assert [name for name in sorted(names) if not readers(name, cls.properties[name])] == []


# -------------------------------------------------------- the examples for the developers

def python_examples(page):
    """Return the Python code blocks of a page."""
    text = (ROOT / page).read_text(encoding="utf-8")
    return re.findall(r"^```python\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)


def run_tests(directory, count):
    """Run the tests written in a directory, with the conftest.py of this one."""
    done = run("-m", "pytest", "-q", "-c", ROOT / "pyproject.toml", "-p", "conftest",
               "-p", "no:cacheprovider", directory)
    assert done[0] == 0 and "%d passed" % count in done[1], done[1]


def test_examples_of_tests(tmp_path):
    for number, example in enumerate(python_examples("DEVELOPMENT.md")):
        (tmp_path / ("test_example_%d.py" % number)).write_text(example, encoding="utf-8")
    run_tests(tmp_path, 3)


@pytest.fixture
def example_modules(tmp_path):
    """The two modules of the page, and the text of its test."""
    init, internal, external, test = python_examples("doc/dev/ecrire-un-module.md")
    for name, content in (("mon_module", internal), ("mon_module_externe", external)):
        (tmp_path / "modules" / name).mkdir(parents=True)
        (tmp_path / "modules" / name / "__init__.py").write_text(init, encoding="utf-8")
        (tmp_path / "modules" / name / "module.py").write_text(content, encoding="utf-8")
    return tmp_path / "modules", test


def test_example_of_an_internal_module(tmp_path, example_modules):
    modules, test = example_modules
    assert "'../modules'" in test
    (tmp_path / "test_mod_example.py").write_text(
        test.replace("'../modules'", repr(str(modules))), encoding="utf-8")
    run_tests(tmp_path / "test_mod_example.py", 1)


def test_example_of_an_external_module(example_modules):
    done = run("-c", """
import sys, time
from shinken.brok import Brok
from shinken.log import logger
from shinken.modulesmanager import ModulesManager
from shinken.objects.module import Module
logger.setLevel('INFO')
manager = ModulesManager('broker', sys.argv[1], [])
manager.set_modules([Module({'module_name': 'one', 'module_type': 'mon-module-externe'})])
manager.load_and_init()
manager.start_external_instances()
module, = manager.instances
module.to_q.put([Brok('host_check_result', {'host_name': 'srv-1', 'state': 'UP'})])
end = time.monotonic() + 20
while module.to_q.qsize() and time.monotonic() < end:
    time.sleep(0.05)
manager.stop_all()
""", example_modules[0])
    assert done[0] == 0, done
    assert "Correctly loaded mon_module_externe as a very-new-style shinken module" in done[1]
    assert "[MonModuleExterne] srv-1 : UP" in done[1]
    assert "[MonModuleExterne] arrêté" in done[1]


# ------------------------------------------------------- what the generator does not read

@pytest.mark.parametrize("module", texts.MODULES, ids=lambda module: module["dir"])
def test_parameters_of_a_module(module):
    """The parameters are not declared: they are the names read in the ``define module``."""
    found = set()
    for path in (ROOT / "modules" / module["dir"]).glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or len(node.args) < 2:
                continue
            function = getattr(node.func, "id", "")
            source, name = node.args[:2]
            if (function in ("getattr", "get_bool_option", "get_int_option")
                    and getattr(source, "id", "") in ("modconf", "mod_conf", "plugin")
                    and isinstance(name, ast.Constant)):
                found.add(name.value)
    # Read by BaseModule for all the modules, but only Livestatus loads the modules it names
    documented = {name for names, _, _ in module["params"] for name in names.split(", ")}
    assert found == documented - {"modules"}


def test_sysctl_is_given_with_sudo():
    """On Debian, it is not in the PATH of an ordinary user: command not found"""
    assert [path.name for path in (ROOT / "doc").rglob("*.md")
            if re.search(r"(?m)^ *sysctl ", path.read_text(encoding="utf-8"))] == []


@pytest.mark.parametrize("page", ("README.rst", "doc/exploitation/01-installation.md"))
def test_the_first_check_does_not_need_the_containers(page):
    """Before 1.4.0, podman-compose refuses "run --no-deps" when they do not exist"""
    before, up, _ = (ROOT / page).read_text(encoding="utf-8").partition(
        "podman-compose up -d\n")
    assert up
    commands = re.findall(r"^ +(podman.*)$", before.replace("\\\n", ""), re.MULTILINE)
    assert [line for line in commands if line.endswith(" check")]
    assert not [line for line in commands if line.startswith("podman-compose run")]


def test_the_image_is_restored_before_the_step_that_runs_it():
    """On another machine, Podman would look for localhost/shinken in a registry"""
    page = (ROOT / "doc/exploitation/05-sauvegarde-restauration.md").read_text(encoding="utf-8")
    commands = re.findall(r"podman (?:image load|run|volume import)\b",
                          page.partition("\n## Restauration\n")[2])
    assert commands[:3] == ["podman image load", "podman run", "podman volume import"]


def test_restore_of_a_hot_copy(tmp_path):
    """The commands of the page, while the broker goes on writing."""
    page = (ROOT / "doc/exploitation/05-sauvegarde-restauration.md").read_text(encoding="utf-8")
    backup = re.search(r'python3 -c "\n(.*?)\n"\n', page, re.DOTALL).group(1)
    restore = re.search(r"sh -ec '\n(.*?)'\n", page, re.DOTALL).group(1)
    live, restored = tmp_path / "live", tmp_path / "restored"
    live.mkdir()
    (live / "retention.dat").write_text("new")
    (live / "retention-backup.dat").write_text("saved")

    def write(count):
        database.executemany("INSERT INTO logs VALUES (?, ?)", [(i, "x" * 200)
                                                               for i in range(count)])
        database.commit()

    # As the module logstore_sqlite
    database = sqlite3.connect(live / "livestatus.db")
    database.execute("PRAGMA journal_mode=WAL")
    database.execute("CREATE TABLE logs (time INT, message TEXT)")
    database.execute("CREATE INDEX logs_time ON logs (time)")
    write(20000)
    subprocess.run([sys.executable, "-c", backup.replace("/var/lib/shinken", str(live))],
                   check=True, timeout=50)
    for _ in range(200):
        write(200)
    shutil.copytree(live, restored)  # podman volume export, then import
    database.close()

    subprocess.run(["sh", "-ec", restore.replace("/var/lib/shinken", str(restored))],
                   check=True, timeout=50)
    assert sorted(os.listdir(restored)) == ["livestatus.db", "retention.dat"]
    assert (restored / "retention.dat").read_text() == "saved"
    database = sqlite3.connect(restored / "livestatus.db")
    try:
        assert database.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert database.execute("SELECT count(*) FROM logs").fetchone() == (20000,)
    finally:
        database.close()


def test_environment_variables():
    found = {name for name in uses() if re.fullmatch(r"SHINKEN_[A-Z_]+", name)}
    for path in (ROOT / "containers").glob("*.sh"):
        found |= set(re.findall(r"\$\{?(SHINKEN_[A-Z_]+)", path.read_text(encoding="utf-8")))
    assert found == {name for name, _, _, _ in texts.ENVIRONMENT} - {"TZ", "MALLOC_ARENA_MAX"}
