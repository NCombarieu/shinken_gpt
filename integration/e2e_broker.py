#!/usr/bin/env python3
"""End-to-end test of what the broker shows: run six real Shinken daemons, and look
at Livestatus and at the status page while schedulers die, return and leave.

One arbiter, two schedulers without any spare, a poller, a reactionner and a broker
with the modules livestatus and status-webui. All of them listen on free ports of
127.0.0.1, with short timeouts.

Checks (each reported PASS/FAIL, exit code 1 if any fails):

1. start      each scheduler has a part of the hosts, and the broker shows them all
2. outage     kill -9 one scheduler: its hosts stay visible with their last state,
              the ones of the other scheduler are still checked
3. return     it is back: all the hosts are checked, and none is shown twice
4. module     kill -9 the process of Livestatus: all the hosts are back at once
5. history    stop the broker, a host goes down and comes back, start the broker: its history
              has the two alerts, once
6. removal    this scheduler and a host leave the configuration: the broker shows
              the remaining hosts, all of them, and nothing else
7. alone      kill -9 the only scheduler: Livestatus and the page stay open, with the
              last states, and /healthz tells the problem; then the scheduler is back
8. stop       SIGTERM stops all the daemons in a few seconds
9. logs       no unexpected error in the logs

Usage (from a source checkout or with Shinken installed)::

    python3 integration/e2e_broker.py
    python3 integration/e2e_broker.py --installed --keep
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import time
import urllib.error
import urllib.request

from e2e_ha import DAYS, LINK, MAIN, HighAvailability, free_ports
from e2e_smoke import E2E, ROOT

DAEMONS = {
    "scheduler-one": "scheduler", "scheduler-two": "scheduler", "poller-master": "poller",
    "reactionner-master": "reactionner", "broker-master": "broker", "arbiter-master": "arbiter",
}
HOSTS = ["host-%d" % number for number in range(1, 7)]

PROPERTIES = {
    "scheduler": "",
    "poller": "min_workers 1\n max_workers 2",
    "reactionner": "min_workers 1\n max_workers 1",
    "broker": "manage_arbiters 1\n modules livestatus, status-webui",
    "arbiter": "host_name arbiter-master.example.com",
}

MODULES = """
define module{{
    module_name     livestatus
    module_type     livestatus
    host            127.0.0.1
    port            {livestatus}
    modules         logstore-sqlite
}}
define module{{
    module_name     logstore-sqlite
    module_type     logstore_sqlite
    database_file   {work}/var/livestatus.db
    archive_path    {work}/var/archives/
}}
define module{{
    module_name             status-webui
    module_type             status_webui
    host                    127.0.0.1
    port                    {page}
    health_max_brok_age     5
}}
"""

OBJECTS = """
define timeperiod{{
    timeperiod_name 24x7
    alias           Always
    {days}
}}
define command{{
    command_name    state
    command_line    {plugins}/check_state.sh {work}/var/$HOSTNAME$.state $HOSTNAME$ {work}/out/checks.log
}}
define contact{{
    contact_name                    admin
    host_notifications_enabled      0
    service_notifications_enabled   0
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_commands      state
    service_notification_commands   state
}}
"""

HOST = """
define host{{
    host_name               {name}
    address                 127.0.0.1
    check_command           state
    check_interval          2
    retry_interval          1
    max_check_attempts      2
    check_period            24x7
    notification_period     24x7
    contacts                admin
}}
define service{{
    host_name               {name}
    service_description     State
    check_command           state
    check_interval          2
    retry_interval          1
    max_check_attempts      2
    check_period            24x7
    notification_period     24x7
    contacts                admin
}}
"""


class Broker(HighAvailability):
    title = "broker"
    expected_errors = (*HighAvailability.expected_errors,
                       "The external module livestatus goes down unexpectedly")

    def __init__(self, args):
        super().__init__(args)
        self.ports = dict(zip([*DAEMONS, "livestatus", "page"], free_ports(len(DAEMONS) + 2)))

    # ------------------------------------------------------------------ setup
    def render(self):
        for directory in ("etc", "log", "out", "var", *("run/" + name for name in DAEMONS)):
            (self.work / directory).mkdir(parents=True, exist_ok=True)
        self.values = {"work": self.work, "plugins": E2E / "plugins",
                       "modules": self.args.modules_dir or ROOT / "modules",
                       "livestatus": self.ports["livestatus"], "page": self.ports["page"],
                       "days": "\n    ".join("%s 00:00-24:00" % day for day in DAYS)}
        template = (E2E / "etc" / "daemons" / "daemon.ini.in").read_text(encoding="utf-8")
        for name, kind in DAEMONS.items():
            if kind == "arbiter":
                self.write("etc/%s.cfg" % name, MAIN.format(name=name, **self.values))
                continue
            text = template.replace("workdir=@WORK@/run", "workdir=@WORK@/run/" + name)
            for key, value in {"@ROLE@d.log": name + ".log", "@ROLE@": kind,
                               "@PORT@": str(self.ports[name]), "@WORK@": str(self.work),
                               "@TLS@": "use_ssl=0",
                               "@MODULES_DIR@": str(self.values["modules"])}.items():
                text = text.replace(key, value)
            self.write("etc/%s.ini" % name, text)
        self.write("etc/modules.cfg", MODULES.format(**self.values))
        self.render_objects(DAEMONS, HOSTS)
        self.state("host-1", 2)
        self.state("host-2", 2)
        self.create_secret()

    def render_objects(self, daemons, hosts):
        """The part of the configuration that changes during the test"""
        links = ["define realm{\n realm_name All\n default 1\n}\n"]
        for name in daemons:
            links.append("define %s{\n    %s_name %s%s    %s\n}\n" % (
                DAEMONS[name], DAEMONS[name], name, LINK.format(port=self.ports[name], spare=0),
                PROPERTIES[DAEMONS[name]]))
        self.write("etc/daemons.cfg", "".join(links))
        self.write("etc/objects.cfg", OBJECTS.format(**self.values)
                   + "".join(HOST.format(name=name) for name in hosts))

    def command(self, name):
        exe = self.program("shinken-" + DAEMONS[name])
        suffix = ["cfg", "-n", name] if DAEMONS[name] == "arbiter" else ["ini"]
        return [*exe, "-c", "%s/%s.%s" % (self.etc, name, suffix[0]), *suffix[1:]]

    # ---------------------------------------------------------------- helpers
    def hosts(self):
        """The hosts that Livestatus shows, with their state and their last check"""
        rows = self.livestatus("GET hosts\nColumns: name state last_check num_services")
        names = [row[0] for row in rows]
        if len(set(names)) != len(names):
            raise RuntimeError("shown twice: %s" % names)
        if any(row[3] != 1 for row in rows):
            raise RuntimeError("services missing: %s" % rows)
        return {name: (state, date) for name, state, date, _ in rows}

    def page(self, path="api/status"):
        url = "http://127.0.0.1:%d/%s" % (self.ports["page"], path)
        try:
            with urllib.request.urlopen(url, timeout=3) as answer:
                return answer.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            return "%d %s" % (error.code, error.read().decode("utf-8"))

    def shown(self, expected):
        """Livestatus and the status page show these hosts, each with its service"""
        status = json.loads(self.page())
        wrong = {what: names for what, names in {
            "Livestatus": sorted(self.hosts()), "page": sorted(status["hosts"]),
            "services of the page": sorted(name.partition("/")[0] for name in status["services"]),
        }.items() if names != sorted(expected)}
        if wrong:
            raise RuntimeError("shown: %s" % wrong)
        return True

    def check(self, name, *steps):
        self.broken = None
        return super().check(name, *steps)

    def always(self, predicate, seconds):
        """Once it is wrong, it is wrong for ever, with the same reason"""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                self.broken = self.broken or (None if predicate() else "wrong")
            except (OSError, ValueError, RuntimeError) as error:
                self.broken = self.broken or repr(error)
            if self.broken:
                raise RuntimeError(self.broken)
            time.sleep(0.2)
        return True

    def checked(self, names):
        """All these hosts are checked again, from now on"""
        date = time.time()

        def recent():
            late = sorted(name for name, (_, last) in self.hosts().items()
                          if name in names and last <= date)
            if late:
                raise RuntimeError("not checked: %s" % late)
            return True
        return self.wait_for(recent, 40, 0.3)

    def alive(self):
        return {name for name, alive in self.livestatus("GET schedulers\nColumns: name alive")
                if alive}

    def instances(self, count):
        return len(self.livestatus("GET status\nColumns: program_start")) == count

    # ----------------------------------------------------------------- checks
    def check_start(self):
        for name in DAEMONS:
            self.start(name)
        return self.check(
            "start",
            ("the daemons answer", lambda: all(map(self.ping, DAEMONS)), 30),
            ("each scheduler has a part", lambda: self.managed("scheduler-one")
             and self.managed("scheduler-two"), 20),
            ("all the hosts are shown", lambda: self.shown(HOSTS), 20),
            ("and checked", lambda: self.checked(HOSTS), 41),
            ("there are two instances", lambda: self.instances(2), 5),
            ("the problems are confirmed", lambda: self.hosts()["host-1"][0] == 1, 10))

    def check_outage(self):
        self.kill("scheduler-two")
        killed = time.time()
        ok = self.check(
            "outage",
            ("nothing disappears before the arbiter knows", lambda: self.always(
                lambda: self.shown(HOSTS), 3), 4),
            ("the arbiter knows", lambda: self.alive() == {"scheduler-one"}, 20),
            ("the broker too", lambda: 0 in self.managed("broker-master").values(), 10),
            ("nothing disappears", lambda: self.always(lambda: self.shown(HOSTS), 10), 11))
        if not ok:
            return
        # Which hosts it had: the others are still checked
        stale = {name for name, (_, date) in self.hosts().items() if date < killed + 2}
        states = {name: state for name, (state, _) in self.hosts().items()}
        self.record("states", 0 < len(stale) < len(HOSTS) and states["host-1"]
                    and not states["host-3"] and bool(self.checked(set(HOSTS) - stale)),
                    "%s keep their last state, the others are checked" % ", ".join(sorted(stale)))

    def check_return(self):
        self.start("scheduler-two")
        self.check(
            "return",
            ("it has its part again", lambda: self.managed("scheduler-two"), 20),
            ("the hosts are checked", lambda: self.checked(HOSTS), 41),
            ("nothing is shown twice", lambda: self.shown(HOSTS) and self.instances(2), 5))

    def check_module(self):
        pids = re.findall(r"livestatus is now started ; pid=(\d+)",
                          self.read("log/broker-master.log"))
        os.kill(int(pids[-1]), signal.SIGKILL)
        self.check(
            "module",
            ("Livestatus is dead", lambda: not self.is_open("livestatus"), 5),
            ("all the hosts are back", lambda: self.shown(HOSTS), 25),
            ("and checked", lambda: self.checked(HOSTS), 41))

    def check_history(self):
        def alerts():
            return ["HOST ALERT: host-3;%s;HARD;2;" % state for state in ("DOWN", "UP")]

        def written():
            logs = self.read("log/scheduler-one.log") + self.read("log/scheduler-two.log")
            return [logs.count(alert) for alert in alerts()]

        self.stop("broker-master", 20)
        ok = True
        for state, expected in ((2, [1, 0]), (0, [1, 1])):
            self.state("host-3", state)
            ok = ok and self.wait_for(lambda: written() == expected, 20, 0.2)
        self.start("broker-master")
        if not ok:
            self.record("history", False, "alerts in the logs of the schedulers: %s" % written())
            return

        def shown():
            rows = self.livestatus("GET log\nColumns: message\nFilter: type = HOST ALERT\n"
                                   "Filter: host_name = host-3")
            return [sum(alert in message for message, in rows) for alert in alerts()]
        self.check(
            "history",
            ("the hosts are back", lambda: self.shown(HOSTS), 40),
            ("and the alerts", lambda: shown() == [1, 1], 10),
            ("only once", lambda: self.always(lambda: shown() == [1, 1], 3), 4),
            ("the hosts are checked", lambda: self.checked(HOSTS), 41))

    def is_open(self, name):
        try:
            return bool(self.hosts() if name == "livestatus" else self.page())
        except OSError:
            return False

    def check_removal(self):
        """Edit the configuration and restart the arbiter, as an administrator does. There is
        only the configuration 0 now, and the scheduler that stays had the other one: the other
        daemons know it with its two ids for a moment"""
        self.remaining = HOSTS[:-1]
        schedulers = [name for name in DAEMONS if DAEMONS[name] == "scheduler"]
        self.removed, self.kept = sorted(schedulers, key=lambda name: list(self.managed(name)))
        self.render_objects([name for name in DAEMONS if name != self.removed], self.remaining)
        self.stop("arbiter-master", 20)
        self.start("arbiter-master")
        self.check(
            "removal",
            ("only the remaining hosts are shown", lambda: self.shown(self.remaining)
             and self.instances(1), 40),
            ("it lasts", lambda: self.always(lambda: self.shown(self.remaining), 5), 6),
            ("they are all checked", lambda: self.checked(self.remaining), 41))
        self.stop(self.removed, 20)

    def check_alone(self):
        before = {name: state for name, (state, _) in self.hosts().items()}
        self.kill(self.kept)
        ok = self.check(
            "alone",
            ("the arbiter knows", lambda: not self.alive(), 20),
            ("the broker too", lambda: set(self.managed("broker-master").values()) == {0}, 10),
            ("Livestatus and the page keep the last states", lambda: self.always(
                lambda: self.shown(self.remaining) and before == {
                    name: state for name, (state, _) in self.hosts().items()}, 10), 11),
            ("/healthz says it", lambda: self.page("healthz").startswith("503 unhealthy"), 10))
        self.start(self.kept)
        if ok:
            self.check(
                "alone back",
                ("the hosts are checked", lambda: self.checked(self.remaining), 41),
                ("/healthz is fine", lambda: self.page("healthz") == "ok\n", 10))

    def check_stop(self):
        names = [name for name in DAEMONS if name != self.removed]
        start = time.monotonic()
        for name in names:
            os.killpg(self.procs[name].pid, signal.SIGTERM)
        self.wait_for(lambda: not any(map(self.running, names)), 15, 0.1)
        wrong = ["%s: status %s" % (name, self.procs[name].poll()) for name in names
                 if self.procs[name].poll() != 0]
        self.record("stop", not wrong, "; ".join(wrong) or
                    "SIGTERM stops the daemons, in %.1f s" % (time.monotonic() - start))

    # ------------------------------------------------------------------- main
    def run(self):
        self.log("workdir %s" % self.work)
        self.render()
        start = time.monotonic()
        try:
            if self.check_start():
                self.check_outage()
                self.check_return()
                self.check_module()
                self.check_history()
                self.check_removal()
                self.check_alone()
                self.check_stop()
                self.check_logs()
        finally:
            for name in reversed(DAEMONS):
                self.stop(name, 10)
        self.log("done in %d s" % (time.monotonic() - start))
        return self.report()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--workdir", help="Directory for configuration, logs and state "
                                          "(default: new temporary directory)")
    parser.add_argument("--modules-dir", help="Shinken modules directory (default: modules/)")
    parser.add_argument("--installed", action="store_true",
                        help="Run the shinken-* commands from PATH instead of bin/")
    parser.add_argument("--keep", action="store_true", help="Keep the workdir on success")
    return Broker(parser.parse_args(argv)).run()


if __name__ == "__main__":
    sys.exit(main())
