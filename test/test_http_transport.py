import base64
import signal
import socket
import time
from types import SimpleNamespace

import pytest
from http_test_server import http_daemon_serving, unused_local_port

from shinken.http_client import (HTTPAbandoned, HTTPClient, HTTPException, HTTPExceptions,
                                 HTTPNobodyThere, abandon_requests_if)
from shinken.satellite import Satellite
from shinken.scheduler import Scheduler


def test_python3_http_transport_handles_json_raw_and_pickled_post_data():
    class API:
        received = None

        def ping(self):
            return True

        def receive(self, value):
            self.received = value
            return True

        receive.method = "post"

        def raw(self):
            return base64.b64encode(b"raw-payload")

        raw.encode = "raw"

        def binary(self):
            return b"unannotated-binary"

    api = API()
    with http_daemon_serving(api) as port:
        client = HTTPClient("127.0.0.1", port, timeout=2)
        assert client.get("ping") is True
        value = {"text": "hé", "blob": b"\x00\xff"}
        args = {"value": value}
        assert client.post("receive", args) == "true"
        assert args == {"value": value}
        assert api.received == value
        assert base64.b64decode(client.get("raw")) == b"raw-payload"
        assert client.get("binary") == b"unannotated-binary"


def test_scheduler_brok_batch_zero_means_all_and_positive_is_a_limit():
    scheduler = SimpleNamespace(
        broks=["global-1", "global-2"],
        brokers={"broker": {"broks": ["private-1", "private-2"]}},
    )

    assert Scheduler.get_broks(scheduler, "broker", 3) == [
        "global-1",
        "global-2",
        "private-1",
    ]
    assert scheduler.broks == []
    assert scheduler.brokers["broker"]["broks"] == ["private-2"]
    assert Scheduler.get_broks(scheduler, "broker", 0) == ["private-2"]


def test_satellite_brok_batch_accepts_http_query_strings():
    class FakeSatellite:
        my_type = "poller"

    satellite = FakeSatellite()
    satellite.broks = ["brok-1", "brok-2"]

    assert Satellite.get_broks(satellite, "1") == ["brok-1"]
    assert satellite.broks == ["brok-2"]
    assert Satellite.get_broks(satellite, "invalid") == ["brok-2"]


def test_http_exception_alias_can_be_combined_with_other_exceptions():
    assert HTTPExceptions is HTTPException

    try:
        raise HTTPException("network failure")
    except (HTTPExceptions, KeyError):
        pass


def test_daemon_that_does_not_run_is_not_a_slow_daemon():
    """The arbiter waits before it declares dead a daemon that is only busy"""
    def failure(host, port):
        with pytest.raises(HTTPException) as info:
            HTTPClient(host, port, timeout=1).get("ping")
        return type(info.value)

    port = unused_local_port()
    assert failure("127.0.0.1", port) is HTTPNobodyThere
    assert failure("no-such-host.invalid", port) is HTTPNobodyThere
    with socket.socket() as sock:
        # The system accepts the connection, the daemon does not answer
        sock.bind(("127.0.0.1", port))
        sock.listen()
        assert failure("127.0.0.1", port) is HTTPException


def test_signal_during_a_request():
    """A daemon that does not answer must not prevent the arbiter from stopping"""
    signals = []
    previous = signal.signal(signal.SIGALRM, lambda *args: signals.append(args))
    abandon_requests_if(lambda: bool(signals))
    try:
        with socket.create_server(("127.0.0.1", 0)) as sock:
            client = HTTPClient("127.0.0.1", sock.getsockname()[1], data_timeout=20)
            start = time.monotonic()
            signal.setitimer(signal.ITIMER_REAL, 0.2)
            with pytest.raises(HTTPAbandoned):
                client.get("ping", wait="long")
        assert signals
        assert time.monotonic() - start < 5
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        abandon_requests_if(None)


def test_satellite_round_robin_can_index_python3_dict_items():
    satellite = SimpleNamespace(
        q_by_mod={"fork": {4: "queue-4", 9: "queue-9"}},
    )

    assert Satellite._got_queue_from_action(
        satellite, SimpleNamespace(id=3)
    ) == (9, "queue-9")
