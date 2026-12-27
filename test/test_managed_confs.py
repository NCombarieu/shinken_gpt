"""The arbiter reads the configurations that a daemon manages, once per check."""

import logging
from unittest import mock

import pytest

from shinken.log import logger
from shinken.objects.schedulerlink import SchedulerLink


@pytest.fixture
def link(monkeypatch):
    monkeypatch.setattr(logger, "propagate", True)
    link = SchedulerLink({"scheduler_name": "scheduler-1", "address": "192.0.2.1"})
    link.con = mock.Mock()
    return link


# A malformed answer is ignored as a whole: what was known before is kept
@pytest.mark.parametrize("answer, managed, warning", [
    ({"1": 12, 2: 13}, {1: 12, 2: 13}, ""),
    ({"1": 12, "x": 13}, {7: 70}, "scheduler-1"),
    ("garbage", {7: 70}, "scheduler-1"),
])
def test_nothing_on_the_standard_output(link, answer, managed, warning, capfd, caplog):
    link.managed_confs = {7: 70}
    link.con.get.return_value = answer
    with caplog.at_level(logging.WARNING, logger="Shinken"):
        link.update_managed_list()
    assert link.managed_confs == managed
    messages = [record.getMessage() for record in caplog.records]
    assert len(messages) == (1 if warning else 0) and all(warning in msg for msg in messages)
    assert "managed" not in "".join(capfd.readouterr())
