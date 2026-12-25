"""Change of log file at midnight, with processes that share the file."""

import datetime
import errno
import logging
import multiprocessing
import os
import time
from logging.handlers import TimedRotatingFileHandler
from unittest import mock

import pytest

from shinken.daemons.pollerdaemon import Poller
from shinken.log import LogFileHandler, logger
from shinken.structured_logging import setup_logging
from shinken_test import time_hacker

fork = multiprocessing.get_context("fork")

DAY = 86400


@pytest.fixture(autouse=True)
def real_time():
    """The clock of shinken_test is not shared by the processes."""
    time_hacker.set_real_time()
    yield
    time_hacker.set_my_time()


@pytest.fixture
def log(tmp_path):
    """Path of the file, a logger that writes in it, and its handler."""
    path = tmp_path / "daemon.log"
    handler = LogFileHandler(str(path))
    log = logging.Logger("rotation")
    log.addHandler(handler)
    yield path, log, handler
    handler.close()


def midnight(handler):
    """It was yesterday when the file was open."""
    handler.rolloverAt = int(time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1)))


def files(path):
    return sorted(name for name in os.listdir(path.parent) if name.startswith(path.name))


def yesterday(path):
    return "%s.%s" % (path.name, datetime.date.today() - datetime.timedelta(days=1))


def run(*functions):
    processes = [fork.Process(target=function) for function in functions]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
    assert [process.exitcode for process in processes] == [0] * len(processes)


def test_processes_write_in_the_new_file(log):
    path, log, handler = log
    log.warning("yesterday")
    renamed = fork.Event()

    def child():
        renamed.wait(30)
        log.warning("child")
        log.warning("child again")

    midnight(handler)
    process = fork.Process(target=child)
    process.start()
    log.warning("parent")
    renamed.set()
    process.join(30)
    log.warning("parent again")
    assert files(path) == [path.name, yesterday(path)]
    assert path.read_text().split("\n") == ["parent", "child", "child again", "parent again", ""]
    assert (path.parent / yesterday(path)).read_text() == "yesterday\n"
    # Until next midnight
    assert time.time() < handler.rolloverAt <= time.time() + DAY + 3600


@pytest.mark.parametrize("turn", range(10))
def test_all_the_processes_at_the_same_time(log, turn):
    path, log, handler = log
    log.warning("yesterday")
    midnight(handler)
    barrier = fork.Barrier(8)

    def child():
        barrier.wait(30)
        log.warning("process %d", os.getpid())

    run(*[child] * 8)
    assert files(path) == [path.name, yesterday(path)]
    assert (path.parent / yesterday(path)).read_text() == "yesterday\n"
    assert len(set(path.read_text().splitlines())) == 8


def test_no_line_is_lost_when_the_file_changes_often(tmp_path):
    """A rotation each second instead of each day."""
    class WithTimeOfWriting(logging.Formatter):
        def format(self, record):
            return "%f %s" % (time.time(), record.getMessage())

    path = tmp_path / "daemon.log"
    handler = LogFileHandler(str(path), when="S", backupCount=0)
    handler.setFormatter(WithTimeOfWriting())
    log = logging.Logger("rotation")
    log.addHandler(handler)
    log.warning("start")

    def child():
        for number in range(700):
            log.warning("%d-%d", os.getpid(), number)
            time.sleep(0.005)

    run(*[child] * 4)
    handler.close()
    names = files(path)
    contents = [(tmp_path / name).read_text().splitlines() for name in names[1:] + names[:1]]
    messages = [line.split()[1] for content in contents for line in content]
    assert len(messages) == len(set(messages)) == 4 * 700 + 1
    assert len(names) >= 3
    # The files follow each other: nobody goes on with an old one until the next rotation. On a
    # slow machine, a line can be late, and a file can stay empty
    times = [[float(line.split()[0]) for line in content] for content in contents if content]
    for before, after in zip(times, times[1:]):
        assert max(before) <= min(after) + 0.5


def remove_first(handler, do_rollover=TimedRotatingFileHandler.doRollover):
    """Python 3.11.2, the one of Debian 12, removes the file that already has the name."""
    name = handler.rotation_filename(None)
    if os.path.exists(name):
        os.unlink(name)
    do_rollover(handler)


@pytest.mark.parametrize("do_rollover", [TimedRotatingFileHandler.doRollover, remove_first])
def test_file_already_renamed_today(log, monkeypatch, do_rollover):
    """After a change of the clock for example: neither lost lines, nor a try at each line."""
    monkeypatch.setattr(TimedRotatingFileHandler, "doRollover", do_rollover)
    path, log, handler = log
    old = path.parent / yesterday(path)
    old.write_text("old\n")
    midnight(handler)
    log.warning("message")
    assert (old.read_text(), path.read_text()) == ("old\n", "message\n")
    assert handler.rolloverAt > time.time()


@pytest.mark.parametrize("sunday", [(2026, 10, 25), (2027, 3, 28)])
@pytest.mark.parametrize("hours, restarted", [((4, 12), False), ((1, 23), True)])
def test_change_of_hour(tmp_path, monkeypatch, sunday, hours, restarted):
    """A daemon that writes nothing on this Sunday before four o'clock, or that is restarted
    before each line."""
    def at(day, hour):
        return time.mktime((*sunday[:2], sunday[2] + day, hour, 0, 0, 0, 0, -1))

    path = tmp_path / "daemon.log"
    path.touch()
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    try:
        os.utime(path, (at(-2, 12), at(-2, 12)))
        handler = LogFileHandler(str(path))
        for day, hour in ((-2, 12), (-1, 12), *[(0, hour) for hour in hours], (1, 12)):
            with mock.patch("time.time", return_value=at(day, hour)):
                if restarted:
                    handler.close()
                    handler = LogFileHandler(str(path))
                handler.handle(logging.makeLogRecord({"msg": "%d %d" % (day, hour)}))
            os.utime(path, (at(day, hour), at(day, hour)))
        handler.close()
    finally:
        monkeypatch.undo()
        time.tzset()
    day = datetime.date(*sunday)
    assert {name: (tmp_path / name).read_text().splitlines() for name in files(path)} == {
        "daemon.log.%s" % (day - datetime.timedelta(days=2)): ["-2 12"],
        "daemon.log.%s" % (day - datetime.timedelta(days=1)): ["-1 12"],
        "daemon.log.%s" % day: ["0 %d" % hour for hour in hours], "daemon.log": ["1 12"]}


def test_file_removed_by_someone(log):
    path, log, handler = log
    path.unlink()
    midnight(handler)
    log.warning("message")
    assert files(path) == [path.name]
    assert path.read_text() == "message\n"


def refuse(function, error):
    return mock.patch(function, side_effect=OSError(error, os.strerror(error)))


@pytest.mark.parametrize("function, error", [
    # Opened by root with --logfile, before the change of user
    ("shinken.log.open", errno.EACCES),
    # The daemon has too many open files at midnight
    ("shinken.log.open", errno.EMFILE),
    ("shinken.log.LogFileHandler._open", errno.EMFILE),
    # Sticky directory, or read only
    ("os.rename", errno.EACCES),
])
def test_no_line_is_lost_when_the_file_cannot_be_changed(log, function, error):
    path, log, handler = log
    log.warning("yesterday")
    midnight(handler)
    with mock.patch("shinken.log.open", open, create=True), refuse(function, error):
        for number in range(3):
            log.warning("today %d", number)
        # The next tries are silent
        handler.rolloverAt = time.time() - 1
        log.warning("today 3")
    lines = [line for name in files(path) for line in (path.parent / name).read_text().split("\n")]
    warning = "Cannot change the log file at midnight, going on in this one: "
    assert [line for line in lines if line and warning not in line] == [
        "yesterday", "today 0", "today 1", "today 2", "today 3"]
    assert len([line for line in lines if warning in line]) == 1
    # Not at each line, but not one day later either
    assert 0 < handler.rolloverAt - time.time() <= 60
    handler.rolloverAt = time.time() - 1
    log.warning("end")
    assert path.read_text() == "end\n"
    assert files(path) == [path.name, yesterday(path)]
    assert handler.rolloverAt - time.time() > 60


def test_file_system_without_locks(log):
    """An NFS server without lock service. Only the daemon renames the file."""
    path, log, handler = log
    log.warning("yesterday")
    midnight(handler)

    def child():
        log.warning("child")
        assert 0 < handler.rolloverAt - time.time() <= 60

    with refuse("fcntl.flock", errno.ENOLCK):
        run(child)
        assert files(path) == [path.name]
        log.warning("today")
        assert path.read_text() == "today\n"
        # The child follows
        midnight(handler)
        handler.rolloverAt = time.time() + 3600
        run(lambda: log.warning("other child"))
    assert path.read_text() == "today\nother child\n"
    assert (path.parent / yesterday(path)).read_text() == "yesterday\nchild\n"


def test_clock_that_was_in_the_future(tmp_path):
    """A machine without battery, before the first answer of its time server."""
    with mock.patch("time.time", return_value=time.time() + 1000 * DAY):
        handler = LogFileHandler(str(tmp_path / "daemon.log"))
    handler.handle(logging.makeLogRecord({"msg": "message"}))
    assert time.time() < handler.rolloverAt <= time.time() + DAY + 3600
    assert files(tmp_path / "daemon.log") == ["daemon.log"]
    handler.close()


def test_special_file_is_never_renamed(tmp_path):
    path = tmp_path / "pipe"
    os.mkfifo(path)
    reader = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    handler = LogFileHandler(str(path))
    try:
        midnight(handler)
        handler.handle(logging.makeLogRecord({"msg": "message"}))
        assert os.read(reader, 100) == b"message\n"
        assert files(path) == ["pipe"]
    finally:
        handler.close()
        os.close(reader)


@pytest.mark.parametrize("line, kept", [("", 5), ("log_backup_count=2", 2),
                                        ("log_backup_count=0", 7)])
def test_number_of_files_kept(tmp_path, monkeypatch, line, kept):
    """For the local log and the one of --logfile."""
    config = tmp_path / "pollerd.ini"
    config.write_text("[daemon]\nlocal_log=%s\n%s\n" % (tmp_path / "local.log", line))
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logging.getLogger(), "handlers", [])
    monkeypatch.setattr(logging.getLogger(), "level", logging.INFO)
    old_umask = os.umask(0o022)
    daemon = Poller(str(config), False, False, False, None, None)
    os.umask(old_umask)
    daemon.load_config_file()
    setup_logging("shinken-poller", log_file=tmp_path / "other.log")
    daemon.register_local_log()
    handlers = [handler for handler in logger.handlers + logging.getLogger().handlers
                if isinstance(handler, LogFileHandler)]
    assert len(handlers) == 2
    for handler in handlers:
        path = tmp_path / os.path.basename(handler.baseFilename)
        for day in range(1, 7):
            (tmp_path / ("%s.2020-01-0%d" % (path.name, day))).touch()
        midnight(handler)
        handler.handle(logging.makeLogRecord({"msg": "message", "levelno": logging.INFO}))
        assert len(files(path)) == kept + 1
        handler.close()
