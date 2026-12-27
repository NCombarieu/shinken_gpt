"""Size of the requests between daemons: a whole configuration is one POST."""

import os

import pytest
from http_test_server import http_daemon_serving

from shinken import http_daemon
from shinken.daemons.arbiterdaemon import Arbiter
from shinken.http_client import HTTPClient, HTTPException
from shinken.safepickle import SafeUnpickler


class API:
    def __init__(self):
        self.received = []

    def ping(self):
        return "pong"

    def receive(self, value, other=None):
        self.received.append((value, other))
        return True

    receive.method = "post"

    def put_conf(self, conf):
        self.received.append(conf)

    put_conf.method = "post"


@pytest.fixture
def api():
    return API()


@pytest.fixture
def client(api):
    with http_daemon_serving(api) as port:
        yield HTTPClient("127.0.0.1", port, timeout=20)


# In base64, 76800 bytes are exactly the 102400 bytes that Bottle keeps in memory.
@pytest.mark.parametrize("size", [1000, 60000, 76700, 76800, 76801, 200000, 5000000])
def test_post_accepts_a_field_of_any_usual_size(api, client, size):
    value = os.urandom(size)
    assert client.post("receive", {"value": value}) == "true"
    assert api.received == [(value, None)]


def test_post_accepts_several_large_fields(api, client):
    value, other = os.urandom(76000), os.urandom(76000)
    assert client.post("receive", {"value": value, "other": other}) == "true"
    assert client.post("receive", {"value": value, "other": 3}) == "true"
    assert api.received == [(value, other), (value, 3)]


def test_too_large_request_gets_413_and_is_logged(api, client, monkeypatch, caplog):
    monkeypatch.setattr(http_daemon, "MAX_REQUEST_SIZE", 100000)
    with pytest.raises(HTTPException, match="413"):
        client.post("receive", {"value": os.urandom(3000000)})
    assert api.received == []
    assert "HTTP request /receive from 127.0.0.1 refused" in caplog.text
    assert "the maximum is 100000" in caplog.text
    # The daemon still answers, on the same connection too
    assert client.post("receive", {"value": 1}) == "true"


def write_configuration(directory, nb_hosts, nb_services):
    lines = ["define timeperiod {", "  timeperiod_name 24x7"]
    lines += ["  %s 00:00-24:00" % day for day in (
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")]
    lines += ["}",
              "define command {", "  command_name check", "  command_line /bin/true $ARG1$", "}",
              "define contact {", "  contact_name admin", "  host_notification_period 24x7",
              "  service_notification_period 24x7", "  host_notification_commands check",
              "  service_notification_commands check", "}"]
    common = ["  check_command check!1", "  check_period 24x7", "  notification_period 24x7",
              "  check_interval 5", "  retry_interval 1", "  max_check_attempts 3",
              "  contacts admin", "}"]
    for i in range(nb_hosts):
        lines += ["define host {", "  host_name srv-%03d" % i, "  address 192.0.2.1"] + common
        for j in range(nb_services):
            lines += ["define service {", "  host_name srv-%03d" % i,
                      "  service_description Service %d" % j] + common
    (directory / "objects.cfg").write_text("\n".join(lines))
    (directory / "modules").mkdir()
    path = directory / "shinken.cfg"
    path.write_text("cfg_file=objects.cfg\nmodules_dir=%s\nlock_file=%s\n"
                    % (directory / "modules", directory / "arbiterd.pid"))
    return path


def test_configuration_of_100_hosts_reaches_the_scheduler(api, tmp_path):
    path = write_configuration(tmp_path, nb_hosts=100, nb_services=10)
    arbiter = Arbiter([str(path)], False, False, False, None, None)
    arbiter.load_config_file()
    realm, = arbiter.conf.realms
    scheduler, = arbiter.conf.schedulers
    package = {"conf": realm.serialized_confs[0], "instance_name": scheduler.get_name()}
    with http_daemon_serving(api) as port:
        scheduler.set_arbiter_satellitemap({"address": "127.0.0.1", "port": port})
        assert scheduler.put_conf(package)
    received, = api.received
    conf = SafeUnpickler.loads(received["conf"])
    assert len(conf.hosts) == 100
    assert len(conf.services) == 1000
