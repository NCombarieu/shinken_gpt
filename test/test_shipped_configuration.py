"""Exercise the real cfg_dir tree shipped to users and the container lab."""
import re
from pathlib import Path

import pytest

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


def test_shipped_illegal_macro_output_chars_are_the_default_ones(config, objects):
    # The ";" must be escaped in the file, or it starts a comment
    default = Config.properties["illegal_macro_output_chars"].default
    assert set(config.illegal_macro_output_chars) == set(default)
    assert ";" in config.illegal_macro_output_chars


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
