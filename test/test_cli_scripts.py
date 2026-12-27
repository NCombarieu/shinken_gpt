"""Smoke tests for the bin/ and libexec/ scripts that have no .py suffix."""

import os
import re
import runpy
import stat
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _python_scripts():
    for folder in ("bin", "libexec"):
        for path in sorted((ROOT / folder).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            first = path.read_bytes().split(b"\n", 1)[0]
            if path.suffix == ".py" or (not path.suffix and b"python" in first):
                yield path


@pytest.mark.parametrize("path", list(_python_scripts()), ids=lambda p: str(p.relative_to(ROOT)))
def test_script_compiles_without_warning(path):
    source = path.read_bytes()
    with warnings.catch_warnings():
        warnings.simplefilter("error", SyntaxWarning)
        compile(source, str(path), "exec")


def _shell_scripts():
    for folder in ("bin", "containers", "debian", "deploy", "integration", "libexec", "packaging",
                   "plugins-local", "test"):
        for path in sorted((ROOT / folder).rglob("*")):
            if path.is_file() and re.match(rb"#!\s*(/usr)?/bin/(env )?(ba|da)?sh\b",
                                           path.read_bytes()[:40]):
                yield path


@pytest.mark.parametrize("path", list(_shell_scripts()), ids=lambda p: str(p.relative_to(ROOT)))
def test_shell_script_calls_only_files_that_exist(path):
    text = path.read_text(encoding="utf-8")
    subprocess.run(["bash", "-n", str(path)], check=True)
    # As the old launchers did, broken by the removal of one of them
    for name in re.findall(r"(?m)^(?:\. |sh |bash )?\"?\$(?:DIR|ROOT_DIR)/([\w./-]+)", text):
        assert (path.parent / name).exists() or (ROOT / name).exists(), name


# Scripts run as-is (libexec is not rewritten by pip); daemon launchers are
# rewritten by pip at install time and are checked elsewhere.
def _shebang_checked():
    for path in _python_scripts():
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith("libexec/") or rel in (
                "bin/shinken", "bin/shinken-discovery", "bin/shinken-healthcheck"):
            yield path


@pytest.mark.parametrize("path", list(_shebang_checked()),
                         ids=lambda p: str(p.relative_to(ROOT)))
def test_script_has_python3_shebang(path):
    first = path.read_bytes().split(b"\n", 1)[0]
    assert first == b"#!/usr/bin/env python3"


def _run(*args, cwd=None):
    return subprocess.run([sys.executable, *args], capture_output=True, text=True,
                          timeout=60, check=False, cwd=cwd)


def test_shinken_cli_help_and_list(tmp_path):
    ini = tmp_path / "shinken.ini"
    proc = _run(str(ROOT / "bin" / "shinken"), "--help")
    assert proc.returncode == 0, proc.stderr
    assert "--list" in proc.stdout
    proc = _run(str(ROOT / "bin" / "shinken"), "--init", "-c", str(ini))
    assert proc.returncode == 0, proc.stderr
    assert "[paths]" in ini.read_text(encoding="utf-8")
    proc = _run(str(ROOT / "bin" / "shinken"), "--list", "-c", str(ini))
    assert proc.returncode == 0, proc.stderr
    for keyword in ("install", "search", "inventory", "doc-serve"):
        assert keyword in proc.stdout
    proc = _run(str(ROOT / "bin" / "shinken"), "-c", str(ini), "no-such-command")
    assert proc.returncode != 0


def test_shinken_discovery_help(tmp_path):
    proc = _run(str(ROOT / "bin" / "shinken-discovery"), "--help", cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "--cfg-input" in proc.stdout


def _load_healthcheck():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader(
        "shinken_healthcheck", str(ROOT / "bin" / "shinken-healthcheck"))
    spec = importlib.util.spec_from_loader("shinken_healthcheck", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_healthcheck_detects_role_from_container_cmdline(tmp_path, monkeypatch):
    healthcheck = _load_healthcheck()
    monkeypatch.delenv("SHINKEN_ROLE", raising=False)
    cmdline = tmp_path / "cmdline"
    cmdline.write_bytes(b"/usr/bin/tini\0--\0/usr/local/bin/shinken-entrypoint\0poller\0")
    assert healthcheck.detect_role(str(cmdline)) == "poller"
    cmdline.write_bytes(b"/usr/bin/python3\0/usr/local/bin/shinken-broker\0-c\0x\0")
    assert healthcheck.detect_role(str(cmdline)) == "broker"
    cmdline.write_bytes(b"/bin/sh\0")
    assert healthcheck.detect_role(str(cmdline)) is None
    monkeypatch.setenv("SHINKEN_ROLE", "arbiter")
    assert healthcheck.detect_role(str(cmdline)) == "arbiter"


@pytest.fixture
def container(tmp_path, monkeypatch):
    """Files that the health check reads in a container: write(name, text) adds one."""
    monkeypatch.delenv("SHINKEN_ROLE", raising=False)
    monkeypatch.setenv("SHINKEN_CONFIG", str(tmp_path / "etc"))
    monkeypatch.setenv("SHINKEN_RUNTIME_CONFIG", str(tmp_path / "runtime"))

    def write(name, text):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return str(path)
    return write


ENTRYPOINT = "/usr/bin/tini\0--\0/usr/local/bin/shinken-entrypoint\0"


def test_healthcheck_follows_the_ini_of_the_daemon(container):
    settings = _load_healthcheck().daemon_settings
    cmdline = container("cmdline", ENTRYPOINT + "scheduler\0")
    assert settings("scheduler", cmdline) == ("localhost", 7768, False)
    # Values as in the shipped files, and a line that needs no interpolation error
    container("etc/daemons/schedulerd.ini",
              "[daemon]\npidfile=%(workdir)s/x.pid\nport=7868 ; ours\nport=7868\nuse_ssl=1\n"
              "host=0.0.0.0\n")
    assert settings("scheduler", cmdline) == ("localhost", 7868, True)
    # The copy made by the entrypoint is the file in use
    container("runtime/daemons/schedulerd.ini", "[daemon]\nport=7968\nhost=192.0.2.5\n")
    assert settings("scheduler", cmdline) == ("192.0.2.5", 7968, False)
    # ... unless the container was started with another one
    other = container("other.ini", "[daemon]\nport=7999\nuse_ssl=yes\n")
    cmdline = container("cmdline", ENTRYPOINT + "scheduler\0-c\0%s\0" % other)
    assert settings("scheduler", cmdline) == ("localhost", 7999, True)
    assert settings("poller", cmdline) == ("localhost", 7771, False)


@pytest.mark.parametrize("folder_owner, main_process_owner, link, port", [
    ("me", 0, False, 7868),       # container, the usual case
    (4242, 4242, False, 7868),    # container, test run by another user
    (0, 0, False, 7868),
    (4242, 0, False, 7768),       # no container: any user can write in /tmp
    ("me", 0, True, 7768),
])
def test_healthcheck_does_not_read_the_folder_of_a_stranger(
        container, tmp_path, monkeypatch, folder_owner, main_process_owner, link, port):
    healthcheck = _load_healthcheck()
    monkeypatch.delenv("SHINKEN_RUNTIME_CONFIG")
    container("runtime/daemons/schedulerd.ini", "[daemon]\nport=7868\n")
    folder = tmp_path / "runtime"
    if link:
        folder.rename(tmp_path / "elsewhere")
        folder.symlink_to(tmp_path / "elsewhere")
    monkeypatch.setattr(healthcheck, "RUNTIME_CONFIG", str(folder), raising=False)
    cmdline = container("cmdline", ENTRYPOINT + "scheduler\0")
    owners = {str(folder): folder_owner, cmdline: main_process_owner}

    def with_owner(function):
        def status(path, **options):
            fields = list(function(path, **options))
            if isinstance(owners.get(path), int):
                fields[stat.ST_UID] = owners[path]
            return os.stat_result(fields)
        return status

    monkeypatch.setattr(os, "stat", with_owner(os.stat))
    monkeypatch.setattr(os, "lstat", with_owner(os.lstat))
    assert healthcheck.daemon_settings("scheduler", cmdline) == ("localhost", port, False)


def test_healthcheck_survives_a_broken_ini(container, capsys):
    settings = _load_healthcheck().daemon_settings
    container("etc/daemons/pollerd.ini", "port=7868\n")
    cmdline = container("cmdline", ENTRYPOINT + "poller\0")
    assert settings("poller", cmdline) == ("localhost", 7771, False)
    assert "cannot read" in capsys.readouterr().err


def test_healthcheck_follows_the_arbiter_object(container):
    import socket
    settings = _load_healthcheck().daemon_settings
    cmdline = container("cmdline", ENTRYPOINT + "arbiter\0")
    container("etc/shinken.cfg", "# use_ssl=0\nuse_ssl=1\ncfg_dir=objects\ncfg_file=one.cfg\n")
    container("etc/one.cfg", "define arbiter {\n arbiter_name spare\n host_name other.example.com\n"
                             " address 192.0.2.9\n port 7779\n}\n")
    container("etc/objects/arbiters/me.cfg",
              "define arbiter{\n\tarbiter_name\tmaster\n\thost_name\t%s ; me\n"
              "    address         localhost   ; here\n    port 7870;tcp\n    use_ssl 0\n}\n"
              % socket.gethostname())
    assert settings("arbiter", cmdline) == ("localhost", 7870, True)
    cmdline = container("cmdline", ENTRYPOINT + "arbiter\0-n\0spare\0-c\0%s\0"
                        % container("etc/shinken.cfg", "cfg_file=one.cfg\ncfg_dir=objects\n"))
    assert settings("arbiter", cmdline) == ("192.0.2.9", 7779, False)


def test_healthcheck_reads_the_shipped_configuration(monkeypatch, tmp_path):
    healthcheck = _load_healthcheck()
    monkeypatch.delenv("SHINKEN_ROLE", raising=False)
    monkeypatch.setenv("SHINKEN_CONFIG", str(ROOT / "etc"))
    monkeypatch.setenv("SHINKEN_RUNTIME_CONFIG", str(tmp_path))
    for role, port in healthcheck.DAEMON_PORTS.items():
        assert os.path.isfile(healthcheck.config_file(role, os.devnull))
        assert healthcheck.daemon_settings(role, os.devnull) == ("localhost", port, False)


def test_healthcheck_probes_a_tls_daemon_without_option(container):
    """use_ssl=1 in the ini: the image, compose and the quadlets give no --ssl."""
    import http.server
    import ssl
    import threading
    trustme = pytest.importorskip("trustme")

    class Pong(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200 if self.path == "/ping" else 404)
            self.end_headers()
            self.wfile.write(b'"pong"')

        def log_message(self, *args):
            pass

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    trustme.CA().issue_cert("localhost").configure_cert(context)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pong)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    script = str(ROOT / "bin" / "shinken-healthcheck")
    port = server.server_address[1]
    try:
        container("etc/daemons/brokerd.ini", "[daemon]\nport=%d\nuse_ssl=1\n" % port)
        proc = _run(script, "--daemon", "broker", "--timeout", "5")
        assert proc.returncode == 0, proc.stdout
        assert proc.stdout.startswith("OK - broker answers on port %d" % port)
        # Explicit options win over the configuration
        proc = _run(script, "--daemon", "broker", "--daemon-host", "127.0.0.1",
                    "--daemon-port", str(port), "--timeout", "5")
        assert proc.returncode == 1
    finally:
        server.shutdown()
        server.server_close()


def test_healthcheck_probe_reflects_daemon_state():
    import http.server
    import threading

    class Pong(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b'"pong"' if self.path == "/ping" else b"nope"
            self.send_response(200 if self.path == "/ping" else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pong)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    script = str(ROOT / "bin" / "shinken-healthcheck")
    try:
        proc = _run(script, "--daemon", "scheduler", "--daemon-port", str(port))
        assert proc.returncode == 0, proc.stdout
        assert proc.stdout.startswith("OK - scheduler")
        # Livestatus required but absent: unhealthy.
        proc = _run(script, "--daemon", "broker", "--daemon-port", str(port),
                    "--livestatus", "--port", str(port), "--timeout", "2")
        assert proc.returncode == 1
        assert "livestatus" in proc.stdout
    finally:
        server.shutdown()
        server.server_close()
    proc = _run(script, "--daemon", "scheduler", "--daemon-port", str(port), "--timeout", "2")
    assert proc.returncode == 1
    assert proc.stdout.startswith("CRITICAL - scheduler")


def test_healthcheck_probe_reaches_ipv6_only_daemon():
    """An arbiter with address localhost can listen on ::1 only (CI containers)."""
    import http.server
    import socket
    import threading

    if not socket.has_ipv6:
        pytest.skip("no IPv6")
    try:
        infos = socket.getaddrinfo("localhost", 0, socket.AF_INET6, socket.SOCK_STREAM)
    except socket.gaierror:
        infos = []
    if not infos:
        pytest.skip("localhost does not resolve to ::1 here")

    class Pong(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b'"pong"' if self.path == "/ping" else b"nope"
            self.send_response(200 if self.path == "/ping" else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Server6(http.server.ThreadingHTTPServer):
        address_family = socket.AF_INET6

    try:
        server = Server6(("::1", 0), Pong)
    except OSError:
        pytest.skip("cannot bind ::1")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        proc = _run(str(ROOT / "bin" / "shinken-healthcheck"), "--daemon", "arbiter",
                    "--daemon-port", str(server.server_address[1]), "--timeout", "2")
        assert proc.returncode == 0, proc.stdout
    finally:
        server.shutdown()
        server.server_close()


def test_modernization_audit_fails_on_syntax_error(tmp_path, capsys):
    import importlib.util
    import json

    spec = importlib.util.spec_from_file_location(
        "modernization_audit", ROOT / "integration" / "modernization_audit.py")
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tool").write_text("#!/usr/bin/env python3\nprint 'py2'\n")
    (tmp_path / "libexec").mkdir()
    (tmp_path / "libexec" / "ok.py").write_text("import re\nre.compile('\\d')\n")
    audit.ROOT = tmp_path
    assert audit.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert report["syntax_errors"][0]["path"] == "bin/tool"
    assert report["counts"]["syntax_warnings"] == 1
    (tmp_path / "bin" / "tool").write_text("#!/usr/bin/env python3\nprint('py3')\n")
    assert audit.main() == 0


def test_shinken_command_finds_the_files_of_the_packages(monkeypatch):
    real = os.path.isdir
    monkeypatch.setattr(os.path, "isdir",
                        lambda path: path == "/usr/lib/shinken/cli" or (
                            not str(path).startswith("/usr/local/lib/shinken") and real(path)))
    values = runpy.run_path(str(ROOT / "bin/shinken"), run_name="shinken_command")
    assert "/usr/lib/shinken/cli" in values["CLI_DIR_CANDIDATES"]
    assert values["LIB_DIR"] == "/usr/lib/shinken"
