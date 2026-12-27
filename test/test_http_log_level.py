"""Log level of a running daemon, read and changed over HTTP."""

import pytest
from http_test_server import http_daemon_serving

from shinken.daemon import Interface
from shinken.http_client import HTTPClient
from shinken.log import logger


class App:
    cur_conf = None


def test_level_read_is_the_one_asked_for():
    old_level = logger.requested_level
    old_levels = [(handler, handler.level) for handler in logger.handlers]
    try:
        with http_daemon_serving(Interface(App())) as port:
            client = HTTPClient("127.0.0.1", port)
            for level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "NOTSET"):
                client.get("set_log_level", {"loglevel": level})
                assert client.get("get_log_level") == level
    finally:
        logger.setLevel(old_level)
        for handler, handler_level in old_levels:
            handler.setLevel(handler_level)


def test_every_endpoint_has_its_own_documentation():
    assert Interface.api.doc != Interface.api_full.doc
    assert "parameters" in Interface.api_full.doc


@pytest.mark.parametrize("level", ["", "LOUD"])
def test_unknown_level_is_refused(level):
    old_level = logger.requested_level
    with pytest.raises(TypeError):
        logger.setLevel(level)
    assert logger.requested_level == old_level
