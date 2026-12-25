"""deploy/gen-certs.sh: certificates accepted by the strictest TLS clients."""

import http.client
import shutil
import ssl
import stat
import subprocess
from pathlib import Path

import pytest
from http_test_server import http_daemon_serving

from shinken.daemon import Interface
from shinken.http_client import HTTPClient

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "gen-certs.sh"

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")


class App:
    cur_conf = None


def gen_certs(directory, *names):
    return subprocess.run([str(SCRIPT), "-d", str(directory), *names], capture_output=True,
                          text=True, timeout=50)


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_daemon_is_accepted_by_a_strict_client(tmp_path):
    done = gen_certs(tmp_path, "poller-2.example.com", "192.0.2.7", "2001:db8::1")
    assert done.returncode == 0, done.stderr
    assert (mode(tmp_path / "ca.key"), mode(tmp_path / "server.key")) == (0o600, 0o600)

    context = ssl.create_default_context(cafile=str(tmp_path / "ca.pem"))
    # On by default since Python 3.13
    context.verify_flags |= ssl.VERIFY_X509_STRICT
    with http_daemon_serving(Interface(App()), use_ssl=True, ca_cert=str(tmp_path / "ca.pem"),
                             ssl_cert=str(tmp_path / "server.cert"),
                             ssl_key=str(tmp_path / "server.key")) as port:
        connection = http.client.HTTPSConnection("127.0.0.1", port, timeout=10, context=context)
        connection.connect()
        names = {name for _, name in connection.sock.getpeercert()["subjectAltName"]}
        connection.request("GET", "/ping")
        assert connection.getresponse().status == 200
        connection.close()
        assert HTTPClient("127.0.0.1", port, use_ssl=True, strong_ssl=True).get("ping") == "pong"
    assert names == {"arbiter", "scheduler", "poller", "reactionner", "broker", "receiver",
                     "localhost", "127.0.0.1", "poller-2.example.com", "192.0.2.7",
                     "2001:DB8:0:0:0:0:0:1"}


def test_existing_files_are_never_replaced(tmp_path):
    assert gen_certs(tmp_path).returncode == 0
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    done = gen_certs(tmp_path, "other.example.com")
    assert done.returncode == 1 and "existe déjà" in done.stderr
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before

    # A new certificate from the same authority
    (tmp_path / "server.key").unlink()
    (tmp_path / "server.cert").unlink()
    assert gen_certs(tmp_path, "other.example.com").returncode == 0
    after = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    assert after.keys() == before.keys()
    assert after["ca.pem"] == before["ca.pem"] and after["ca.key"] == before["ca.key"]
    assert after["server.cert"] != before["server.cert"]


@pytest.mark.parametrize("name", ["bad,DNS:evil.example.com", "two words", ""])
def test_wrong_name_is_refused(tmp_path, name):
    done = gen_certs(tmp_path, name)
    assert done.returncode == 1 and "non valide" in done.stderr
    assert list(tmp_path.iterdir()) == []


def test_missing_directory_or_half_an_authority_is_an_error(tmp_path):
    assert gen_certs(tmp_path / "missing").returncode == 1
    (tmp_path / "ca.pem").write_text("without its key")
    done = gen_certs(tmp_path)
    assert done.returncode == 1 and "ca.key" in done.stderr
    assert [path.name for path in tmp_path.iterdir()] == ["ca.pem"]
