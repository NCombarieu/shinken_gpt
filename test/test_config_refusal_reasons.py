"""What refuses a configuration is an error: shinken-reload shows nothing else."""

import logging

import pytest

from shinken.objects.checkmodulation import CheckModulation
from shinken.objects.escalation import Escalation
from shinken.objects.notificationway import NotificationWay


@pytest.mark.parametrize("cls, params, reason", [
    (NotificationWay, {"notificationway_name": "mail"},
     "[notificationway::mail] the service_notification_period is invalid"),
    (NotificationWay, {"notificationway_name": "mail"},
     "[notificationway::mail] do not have any host_notification_commands defined"),
    (CheckModulation, {"checkmodulation_name": "night"},
     "[checkmodulation::night] do not have any check_command defined"),
    (Escalation, {"escalation_name": "boss"}, "boss: I do not have contacts nor contact_groups"),
    (Escalation, {"escalation_name": "boss"}, "boss: I do not have first_notification"),
    (Escalation, {"escalation_name": "boss", "last_notification_time": "60"},
     "boss: I do not have first_notification_time"),
])
def test_reason_is_an_error(caplog, cls, params, reason):
    item = cls(params)
    with caplog.at_level(logging.INFO):
        assert not item.is_correct()
    errors = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert [error for error in errors if reason in error], caplog.text
    assert [record for record in caplog.records if record.levelno != logging.ERROR] == []
