"""What the arbiter tells about its objects over HTTP."""

import json

import pytest
from http_test_server import http_daemon_serving

from shinken.daemons.arbiterdaemon import IForArbiter
from shinken.http_client import HTTPClient, HTTPException
from shinken.objects.config import Config

CONFIG = """# IMPORTEDFROM=objects.cfg
$DB_PASSWORD$=value-of-the-macro
define host {
    host_name           web
    address             192.0.2.1
    _SNMPCOMMUNITY      secret-1
    _DbPassword         secret-2
    _API_KEY            secret-3
    _AUTH_TOKEN         secret-4
    _CLIENT_SECRET      secret-5
    _ROOM               B42
}
define contact {
    contact_name        admin
    email               admin@example.com
    password            secret-6
}
define command {
    command_name        check_ping
    command_line        $PLUGINSDIR$/check_ping
}
"""


class App:
    cur_conf = None


@pytest.fixture(scope="module")
def client():
    app = App()
    app.conf = Config()
    raw = app.conf.read_config_buf(CONFIG)
    app.conf.load_params(["$DB_PASSWORD$=value-of-the-macro"])
    app.conf.create_objects(raw)
    with http_daemon_serving(IForArbiter(app)) as port:
        yield HTTPClient("127.0.0.1", port)


def test_objects_are_given_as_a_list_without_their_secrets(client):
    tables = {table: client.get("get_objects_properties", {"table": table})
              for table in IForArbiter.OBJECT_TABLES}
    host, = tables["hosts"]
    assert (host["host_name"], host["address"]) == ("web", "192.0.2.1")
    assert host["customs"]["_ROOM"] == "B42"
    assert host["customs"]["_SNMPCOMMUNITY"] == "********"
    contact, = tables["contacts"]
    assert contact["email"] == "admin@example.com" and "password" not in contact
    assert "check_ping" in [command["command_name"] for command in tables["commands"]]
    assert "secret-" not in json.dumps(tables)


@pytest.mark.parametrize("table", ["$DB_PASSWORD$", "shared_secret_file", "pollers",
                                   "resource_macros_names", "__dict__", "unknown"])
def test_other_attributes_are_refused(client, table):
    with pytest.raises(HTTPException, match="403"):
        client.get("get_objects_properties", {"table": table})


def test_whole_configuration_is_not_served(client):
    with pytest.raises(HTTPException, match="404"):
        client.get("get_config")
