"""File of the secret shared by the daemons, and the shinken-secret command."""

import os
import runpy
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from shinken.misc import sharedsecret
from shinken.misc.sharedsecret import SharedSecretError, find_secret_file, load_secret

COMMAND = Path(__file__).resolve().parents[1] / "bin" / "shinken-secret"


@pytest.fixture
def default_files(tmp_path, monkeypatch):
    files = (str(tmp_path / "etc_secret"), str(tmp_path / "var_secret"))
    monkeypatch.setattr(sharedsecret, "DEFAULT_FILES", files)
    monkeypatch.delenv(sharedsecret.ENV_VARIABLE, raising=False)
    return [Path(path) for path in files]


def test_resolution_order(default_files, tmp_path, monkeypatch):
    etc, var = default_files
    assert (find_secret_file(), load_secret()) == ("", "")
    var.write_text("from-var\n")
    assert load_secret() == "from-var"
    etc.write_text("from-etc\n")
    assert load_secret() == "from-etc"
    by_env, by_option = tmp_path / "env", tmp_path / "option"
    by_env.write_text("from-env")
    by_option.write_text("from-option")
    monkeypatch.setenv(sharedsecret.ENV_VARIABLE, str(by_env))
    assert load_secret() == "from-env"
    assert load_secret(str(by_option)) == "from-option"
    # A variable left empty by a compose file is not set
    monkeypatch.setenv(sharedsecret.ENV_VARIABLE, "")
    assert load_secret() == "from-etc"


@pytest.mark.parametrize("content, reason", [
    (None, "No such file"),
    (b"", "is empty"),
    (b" \n", "is empty"),
    (b"two words", "single word"),
    (b"line1\nX-Other: 1", "single word"),
    ("héhé".encode(), "single word"),
])
def test_explicit_file_that_is_not_valid_is_an_error(default_files, tmp_path, monkeypatch,
                                                     content, reason):
    default_files[0].write_text("must-not-be-used")
    path = tmp_path / "explicit"
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(SharedSecretError, match=reason) as error:
        load_secret(str(path))
    assert str(path) in str(error.value)
    assert "two" not in str(error.value) and "line1" not in str(error.value)
    monkeypatch.setenv(sharedsecret.ENV_VARIABLE, str(path))
    with pytest.raises(SharedSecretError, match=reason):
        load_secret()


def test_unusable_default_file_does_not_fall_back_to_the_next(default_files):
    default_files[0].write_text("")
    default_files[1].write_text("other")
    with pytest.raises(SharedSecretError, match="is empty"):
        load_secret()


def test_created_file(tmp_path):
    path = tmp_path / "secret"
    old_umask = os.umask(0o077)
    try:
        assert sharedsecret.create_secret_file(str(path)) is True
    finally:
        os.umask(old_umask)
    secret = sharedsecret.read_secret(str(path))
    assert len(secret) == 64
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert sharedsecret.create_secret_file(str(path)) is False
    assert sharedsecret.read_secret(str(path)) == secret
    assert os.listdir(tmp_path) == ["secret"]


def test_simultaneous_creations_give_one_secret(tmp_path):
    for i in range(20):
        path = str(tmp_path / ("secret%d" % i))

        def create_and_read(_, path=path):
            created = sharedsecret.create_secret_file(path)
            return created, sharedsecret.read_secret(path)

        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(create_and_read, range(6)))
        assert [created for created, _ in results].count(True) == 1
        assert len({secret for _, secret in results}) == 1
    assert len(os.listdir(tmp_path)) == 20


def run_command(*args, env_file=None):
    env = {k: v for k, v in os.environ.items() if k != sharedsecret.ENV_VARIABLE}
    if env_file:
        env[sharedsecret.ENV_VARIABLE] = str(env_file)
    return subprocess.run([sys.executable, str(COMMAND), *args], env=env, timeout=50,
                          capture_output=True, text=True)


def test_command_creates_then_keeps_the_file_and_never_shows_the_secret(tmp_path):
    path = tmp_path / "secret"
    first = run_command("create", "--file", str(path))
    assert (first.returncode, first.stdout) == (0, "%s\n" % path), first.stderr
    # The daemons that already run keep refusing everything
    assert "restart the daemons" in first.stderr
    secret = path.read_text().strip()
    for done in (run_command("create", env_file=path), run_command("check", env_file=path)):
        assert (done.returncode, done.stdout) == (0, "%s\n" % path), done.stderr
        assert secret not in first.stderr + done.stderr
    assert path.read_text().strip() == secret


@pytest.mark.parametrize("args, reason", [
    (["check", "--file", "{dir}/missing"], "No such file"),
    (["check", "--file", "{dir}/open"], "open to every local user"),
    (["check", "--file", "{dir}/empty"], "is empty"),
    (["create", "--file", "{dir}/empty"], "is empty"),
    (["create", "--file", "{dir}/missing/secret"], "cannot create"),
    (["create", "--file", "{dir}/new", "--group", "no-such-group"], "unknown group"),
])
def test_command_reports_the_problems(tmp_path, args, reason):
    (tmp_path / "empty").touch()
    (tmp_path / "open").write_text("secret-value")
    (tmp_path / "open").chmod(0o644)
    done = run_command(*[arg.format(dir=tmp_path) for arg in args])
    assert done.returncode == 1
    assert reason in done.stderr
    assert "Traceback" not in done.stderr and "secret-value" not in done.stderr


def test_message_without_secret_tells_everything_to_do():
    assert sharedsecret.NO_SECRET.endswith(
        'Create the secret with "shinken-secret create", copy it to every machine running a '
        'daemon, then restart the daemons')


@pytest.mark.parametrize("uid, gid, mode, accepted", [
    (0, 0, 0o600, False), (0, 4242, 0o600, False), (0, 0, 0o640, False),
    (0, 4242, 0o640, True), (4242, 4242, 0o600, True), (4242, 0, 0o400, True),
])
def test_check_by_root_of_a_file_that_the_daemons_cannot_read(tmp_path, monkeypatch, capsys,
                                                             uid, gid, mode, accepted):
    """Root reads everything: "check" said that all was fine, and the daemons did not start."""
    path = tmp_path / "secret"
    path.write_text("secret-value")
    fields = list(path.stat())
    fields[stat.ST_UID], fields[stat.ST_GID], fields[stat.ST_MODE] = uid, gid, stat.S_IFREG | mode
    command = runpy.run_path(str(COMMAND))
    monkeypatch.setattr(os, "stat", lambda path, **options: os.stat_result(fields))
    monkeypatch.setattr(sys, "argv", ["shinken-secret", "check", "--file", str(path)])
    if accepted:
        command["main"]()
        assert capsys.readouterr().out == "%s\n" % path
    else:
        with pytest.raises(SystemExit, match="only root can read %s.*root:shinken.*640" % path):
            command["main"]()
