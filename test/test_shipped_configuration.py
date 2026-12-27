"""Exercise the real cfg_dir tree shipped to users and the container lab."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from shinken.daemons.brokerdaemon import Broker
from shinken.daemons.pollerdaemon import Poller
from shinken.daemons.reactionnerdaemon import Reactionner
from shinken.daemons.receiverdaemon import Receiver
from shinken.daemons.schedulerdaemon import Shinken
from shinken.macroresolver import MacroResolver
from shinken.notification import Notification
from shinken.objects.config import Config
from shinken.objects.contact import Contact
from shinken.objects.host import Host
from shinken.objects.service import Service

ROOT = Path(__file__).resolve().parents[1]
ETC = ROOT / "etc"


@pytest.fixture
def config():
    config = Config()
    config.read_config_silent = 1
    return config


@pytest.fixture
def objects(config):
    return config.read_config_buf(config.read_config([str(ETC / "shinken.cfg")]))


def test_shipped_configuration_parses_without_phantom_brokers(config, objects):
    assert config.conf_is_correct
    assert [broker["broker_name"] for broker in objects["broker"]] == [["broker-master"]]
    assert all("broker_timeseries" not in module.get("module_type", [])
               for module in objects["module"])


def verify(etc, tmp_path):
    """Exit code of shinken-arbiter -v, and what it complains about."""
    secret = tmp_path / "secret"
    secret.write_text("only-for-this-test\n")
    secret.chmod(0o600)
    main = etc / "shinken.cfg"
    main.write_text(re.sub(r"(?m)^modules_dir=.*", "modules_dir=%s" % (ROOT / "modules"),
                           main.read_text("utf-8")), "utf-8")
    # -n: with a host_name, the arbiter looks for the one of this machine
    done = subprocess.run([sys.executable, ROOT / "bin" / "shinken-arbiter", "-v",
                           "-n", "arbiter-master", "-c", main],
                          env={**os.environ, "SHINKEN_SHARED_SECRET_FILE": str(secret)},
                          capture_output=True, text=True, timeout=50, check=False)
    lines = (done.stdout + done.stderr).splitlines()
    return done.returncode, [line for line in lines if "INFO" not in line]


def test_shipped_configuration_is_accepted_without_warning(tmp_path):
    etc = shutil.copytree(ETC, tmp_path / "etc")
    assert verify(etc, tmp_path) == (0, [])


def test_commented_examples_are_accepted_without_warning(tmp_path):
    """All of them at the same time: each one needs what another one defines.

    An example is a whole definition ("#define host {"...), or a directive just after its
    "#". A text has a space there.
    """
    # It adds a module, with a warning, and the secret is the one of the machine
    not_here = r"command_file=|shared_secret_file="
    etc = shutil.copytree(ETC, tmp_path / "etc")
    kinds = set()
    for path in etc.rglob("*.cfg"):
        text = path.read_text("utf-8")
        kinds.update(re.findall(r"(?m)^#define (\w+)", text))
        text = re.sub(r"(?ms)^#define .*?^#\}", lambda block: re.sub(
            r"(?m)^#", "", block.group()), text)
        path.write_text(re.sub(r"(?m)^( *)#(?=\w)(?!%s)" % not_here, r"\1", text), "utf-8")
    assert verify(etc, tmp_path) == (0, [])
    assert kinds >= {"host", "service", "servicegroup", "contactgroup", "hostdependency",
                     "servicedependency", "escalation", "serviceescalation", "module"}


def test_shipped_illegal_macro_output_chars_are_the_default_ones(config, objects):
    # The ";" must be escaped in the file, or it starts a comment
    default = Config.properties["illegal_macro_output_chars"].default
    assert set(config.illegal_macro_output_chars) == set(default)
    assert ";" in config.illegal_macro_output_chars


CERTIFICATES = {"ca_cert": "/etc/shinken/certs/ca.pem",
                "server_cert": "/etc/shinken/certs/server.cert",
                "server_key": "/etc/shinken/certs/server.key"}


DAEMONS = {"scheduler": Shinken, "poller": Poller, "reactionner": Reactionner,
           "broker": Broker, "receiver": Receiver}


def test_ini_files_have_the_same_lines():
    """An administrator who knows one of the five files knows the others."""
    texts = {}
    for role, daemon_class in DAEMONS.items():
        text = (ETC / "daemons" / ("%sd.ini" % role)).read_text(encoding="utf-8")
        port = "\nport=%d\n" % daemon_class.properties["port"].default
        assert port in text
        texts[role] = text.replace(role, "ROLE").replace(port, "\nport=PORT\n")
    texts["broker"], _, modules = texts["broker"].partition("\n#-- Modules externes --\n")
    assert "\nmax_queue_size=" in modules
    assert set(texts.values()) == {texts["scheduler"]}


@pytest.mark.parametrize("role", DAEMONS)
def test_ini_files_only_have_useful_options(role):
    """The others are ignored: an old name without any message."""
    properties = DAEMONS[role].properties
    text = (ETC / "daemons" / ("%sd.ini" % role)).read_text(encoding="utf-8")
    options = set(re.findall(r"(?m)^#?(\w+)=", text))
    assert {"port", "host", "modules_dir", "use_ssl"} <= options
    # logdir is only used by the line of local_log
    assert {name for name in options - {"logdir"}
            if name not in properties or not properties[name].managed} == set()


@pytest.mark.parametrize("role", DAEMONS)
def test_tls_only_needs_use_ssl(role, tmp_path, monkeypatch):
    """As etc/certs/README.md says: the paths of the certificates are already right."""
    daemon_class, name = DAEMONS[role], "%sd.ini" % role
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


def test_shipped_commands_can_run(config, objects):
    known = set(MacroResolver.macros)
    for cls in (Host, Service, Contact, Notification, Config):
        known.update(cls.macros)
    # $PLUGINSDIR$, $SMTP_HOST$...: the files of resource.d
    known.update(config.resource_macros_names)
    custom = re.compile(r"ARG\d+|_(HOST|SERVICE|CONTACT)\w+")
    commands = {command["command_name"][0]: command for command in objects["command"]}
    assert "check_ping" in commands
    unknown = {(name, macro) for name, command in commands.items()
               for macro in re.findall(r"\$(\w+)\$", command["command_line"][0])
               if macro not in known and not custom.fullmatch(macro)}
    assert unknown == set()
    # No other worker is shipped for the pollers and the reactionners
    assert {name for name, command in commands.items() if "module_type" in command} == set()


def test_accounts_are_with_the_configuration(config, objects):
    """The packages replace the files of $PLUGINSDIR$, which everybody can read."""
    lines = {command["command_name"][0]: command["command_line"][0].split()
             for command in objects["command"]}
    files = {name: [word for word in line if word.endswith(".ini")]
             for name, line in lines.items() if any(word.endswith(".ini") for word in line)}
    assert files == dict.fromkeys(["notify-host-by-xmpp", "notify-service-by-xmpp"],
                                  ["/etc/shinken/notify_by_xmpp.ini"])


def test_https_commands(config, objects):
    # The first two accept any certificate, as before. integration/podman-lab.sh runs
    # the four against a self-signed one.
    lines = {command["command_name"][0]: command["command_line"][0].split()
             for command in objects["command"]
             if command["command_name"][0].startswith("check_https")}
    checks = {name: (line[0].rpartition("/")[2], "-D" in line) for name, line in lines.items()}
    assert checks == {
        "check_https": ("check_http", False),
        "check_https_certificate": ("check_http", False),
        "check_https_verified": ("check_curl", True),
        "check_https_certificate_verified": ("check_curl", True),
    }


def test_check_by_ssh_is_not_disturbed_by_the_warnings_of_ssh(config, objects):
    # The plugin is UNKNOWN as soon as ssh writes something: the new key of the host at
    # the first check, or the banner of the server at each one
    line, = [command["command_line"][0] for command in objects["command"]
             if command["command_name"][0] == "check_by_ssh"]
    assert " -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR " in line
