"""Lines of the log of the daemons that must tell what really happens."""

import logging

import pytest
from test_stats_struct import DAEMONS, restored_process  # noqa: F401 (a fixture)

from shinken.external_command import ExternalCommand


@pytest.fixture
def debug_log(caplog):
    caplog.set_level(logging.DEBUG, logger="Shinken")
    return caplog


@pytest.mark.parametrize("kind", ["broker", "poller", "reactionner", "receiver"])
def test_command_received_from_a_module(kind, debug_log):
    DAEMONS[kind]().add(ExternalCommand("[1] DISABLE_HOST_CHECK;srv-1"))
    line, = [record.getMessage() for record in debug_log.records
             if "external command" in record.getMessage()]
    assert "[1] DISABLE_HOST_CHECK;srv-1" in line
