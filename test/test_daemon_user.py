"""A daemon refuses to run as root, unless the administrator insists."""

import getpass
import grp
import os

import pytest

from shinken.daemons.pollerdaemon import Poller

ME = getpass.getuser()
MY_GROUP = grp.getgrgid(os.getgid()).gr_name


@pytest.fixture
def poller(tmp_path):
    def create(**options):
        config = tmp_path / "pollerd.ini"
        config.write_text("[daemon]\n" + "".join("%s=%s\n" % item for item in options.items()))
        daemon = Poller(str(config), False, False, False, None, None)
        daemon.load_config_file()
        return daemon

    old_umask = os.umask(0o022)
    yield create
    os.umask(old_umask)


@pytest.fixture
def identity(monkeypatch):
    """Record the identity taken by the daemon instead of changing ours."""
    taken = {}
    monkeypatch.setattr(os, "initgroups", lambda user, gid: None)
    monkeypatch.setattr(os, "setregid", lambda real, effective: taken.update(gid=effective))
    monkeypatch.setattr(os, "setreuid", lambda real, effective: taken.update(uid=effective))
    monkeypatch.setattr(os, "getuid", lambda: 4242)
    return taken


@pytest.mark.parametrize("user, group", [("root", MY_GROUP), (ME, "root"), ("root", "root")])
@pytest.mark.parametrize("option", [{}, {"idontcareaboutsecurity": "0"}])
def test_root_is_refused(poller, identity, caplog, user, group, option):
    with pytest.raises(SystemExit) as error:
        poller(user=user, group=group, **option).change_to_user_group()
    assert error.value.code == 2
    assert "idontcareaboutsecurity=yes" in caplog.text
    assert identity == {}


@pytest.mark.parametrize("value", ["1", "yes"])
def test_root_is_accepted_when_asked_for(poller, identity, value):
    poller(user="root", group="root", idontcareaboutsecurity=value).change_to_user_group()
    assert identity == {"uid": 0, "gid": 0}


@pytest.mark.parametrize("value", ["0", "1"])
def test_ordinary_user_is_accepted(poller, identity, value):
    if "root" in (ME, MY_GROUP):
        pytest.skip("needs an ordinary user")
    daemon = poller(user=ME, group=MY_GROUP, idontcareaboutsecurity=value)
    daemon.change_to_user_group()
    assert identity == {"uid": daemon.find_uid_from_name(), "gid": os.getgid()}
