"""Exercise the real cfg_dir tree shipped to users and the container lab."""
import os
from pathlib import Path

import pytest

from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken
from shinken.objects.config import Config

ROOT = Path(__file__).resolve().parents[1]


def test_shipped_configuration_parses_without_phantom_brokers():
    root = Path(__file__).resolve().parents[1]
    config = Config()
    config.read_config_silent = 1
    objects = config.read_config_buf(config.read_config([str(root / "etc/shinken.cfg")]))
    assert config.conf_is_correct
    assert [broker["broker_name"] for broker in objects["broker"]] == [["broker-master"]]
    assert all("broker_timeseries" not in module.get("module_type", [])
               for module in objects["module"])


def test_shipped_illegal_macro_output_chars_are_the_default_ones():
    root = Path(__file__).resolve().parents[1]
    config = Config()
    config.read_config_silent = 1
    config.read_config_buf(config.read_config([str(root / "etc/shinken.cfg")]))
    # The ";" must be escaped in the file, or it starts a comment
    default = Config.properties["illegal_macro_output_chars"].default
    assert set(config.illegal_macro_output_chars) == set(default)
    assert ";" in config.illegal_macro_output_chars


CERTIFICATES = {"ca_cert": "/etc/shinken/certs/ca.pem",
                "server_cert": "/etc/shinken/certs/server.cert",
                "server_key": "/etc/shinken/certs/server.key"}


@pytest.mark.parametrize("daemon_class", [Shinken, Poller, Reactionner, Broker, Receiver])
def test_tls_only_needs_use_ssl(daemon_class, tmp_path, monkeypatch):
    """As etc/certs/README.md says: the paths of the certificates are already right."""
    name = "%sd.ini" % daemon_class.properties["pidfile"].default.partition("d.pid")[0]
    text = (ROOT / "etc/daemons" / name).read_text()
    for option, path in CERTIFICATES.items():
        assert "\n#%s=%s\n" % (option, path) in text
    config = tmp_path / name
    config.write_text(text.replace("\nuse_ssl=0\n", "\nuse_ssl=1\n"))
    daemon = daemon_class(str(config), False, False, False, None, None)
    daemon.load_config_file()
    assert daemon.use_ssl

    exists = os.path.exists
    servers = []
    monkeypatch.setattr(os.path, "exists",
                        lambda path: path in CERTIFICATES.values() or exists(path))
    monkeypatch.setattr("shinken.daemon.set_client_defaults", lambda **options: None)
    monkeypatch.setattr("shinken.daemon.HTTPDaemon", lambda *args: servers.append(args))
    # A relative path would start from here
    monkeypatch.chdir(tmp_path)
    daemon.setup_pyro_daemon()
    (_host, _port, _backend, use_ssl, ca_cert, ssl_key, ssl_cert, *_), = servers
    assert use_ssl
    assert {"ca_cert": ca_cert, "server_cert": ssl_cert, "server_key": ssl_key} == CERTIFICATES


def test_paths_of_the_certificates_of_the_arbiter():
    config = Config()
    config.read_config_silent = 1
    config.read_config_buf(config.read_config([str(ROOT / "etc/shinken.cfg")]))
    for option, path in CERTIFICATES.items():
        assert getattr(config, option) == path
        assert Config.properties[option].default == path
