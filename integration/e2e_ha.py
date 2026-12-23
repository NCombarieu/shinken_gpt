#!/usr/bin/env python3
"""End-to-end test of the high availability: run real Shinken daemons and kill the ones
that lead, then a whole machine.

All of them listen on free ports of 127.0.0.1, with short timeouts. Each check is
reported PASS/FAIL, and the exit code is 1 if any fails.

First with nine daemons: two arbiters and two schedulers (one spare of each), two
pollers (one is passive, the scheduler connects to it), a passive reactionner, a
broker and a receiver.

1. start      the masters lead, the spares wait, the checks and the notifications run
2. scheduler  kill -9 the active scheduler: the spare takes over, with the retention;
              a command sent in the meantime is applied, only once
3. return     the killed scheduler is back: it waits, nothing moves
4. arbiter    kill -9 the master arbiter: the spare takes over
5. master     the master is back with a new configuration: it is loaded by the running
              daemons, and the spare arbiter goes back to sleep
6. hang       a poller that does not answer any more does not block the arbiter
7. secret     the active scheduler is restarted without the right shared secret: the
              other one takes over
8. stop       SIGTERM stops all the daemons in a few seconds, as systemd sends it
9. logs       no error and no traceback in the logs

Then with the two machines of doc/exploitation/15-haute-disponibilite.md, ten daemons:

1. before     the machine a leads, a problem is notified
2. during     the machine a does not answer any more, all its daemons are frozen: the
              machine b does everything, and notifies a new problem
3. after      the machine a restarts: it leads again, and notifies a new problem
4. once       each of these problems was notified exactly once
5. stop, logs as above

Usage (from a source checkout or with Shinken installed)::

    python3 integration/e2e_ha.py
    python3 integration/e2e_ha.py --installed --keep
"""

from __future__ import annotations

import argparse
import json
import os
import random
import signal
import socket
import sys
import time
import urllib.request

from e2e_smoke import E2E, ROOT, Smoke

# A daemon is dead after 6 seconds without an answer, or at once if it is killed. A
# spare arbiter waits the same time
LINK = """
    address             127.0.0.1
    port                {port}
    spare               {spare}
    timeout             2
    data_timeout        20
    max_check_attempts  3
    check_interval      2
"""

PROPERTIES = {
    "scheduler": "modules retention-pickle",
    "poller": "min_workers 1\n max_workers 2",
    "poller-passive": "min_workers 1\n max_workers 2\n passive 1\n poller_tags passive",
    "reactionner": "min_workers 1\n max_workers 2",
    "reactionner-passive": "min_workers 1\n max_workers 2\n passive 1",
    "broker": "manage_arbiters 1\n modules livestatus",
    "broker-b": "manage_arbiters 1\n modules livestatus-b",
    "receiver": "direct_routing 1\n modules named-pipe-receiver",
    # The host name would make each arbiter recognize itself in the first one
    "arbiter": "host_name {name}.example.com\n modules named-pipe",
}

MAIN = """
cfg_file={work}/etc/daemons.cfg
cfg_file={work}/etc/modules.cfg
cfg_file={work}/etc/objects.cfg
interval_length=1
max_service_check_spread=0
max_host_check_spread=0
retention_update_interval=1
log_external_commands=1
enable_environment_macros=0
workdir={work}/run/{name}
lock_file={work}/run/{name}/arbiterd.pid
local_log={work}/log/{name}.log
modules_dir={modules}
daemon_enabled=1
"""

MODULES = """
define module{{
    module_name     livestatus
    module_type     livestatus
    host            127.0.0.1
    port            {livestatus}
    modules         logstore-null
}}
define module{{
    module_name     livestatus-b
    module_type     livestatus
    host            127.0.0.1
    port            {livestatus_b}
    modules         logstore-null
}}
define module{{
    module_name     logstore-null
    module_type     logstore_null
}}
# The two schedulers share it, as they would do with a network file system
define module{{
    module_name     retention-pickle
    module_type     pickle_retention_file
    path            {work}/var/retention.dat
}}
# A relative path: each arbiter has its own one in its workdir
define module{{
    module_name     named-pipe
    module_type     named_pipe
    command_file    nagios.cmd
}}
define module{{
    module_name     named-pipe-receiver
    module_type     named_pipe
    command_file    {work}/run/receiver-master/nagios.cmd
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
    command_line    {plugins}/check_state.sh {work}/var/$ARG1$.state $ARG1$ {work}/out/checks.log
}}
define command{{
    command_name    notify
    command_line    echo "$NOTIFICATIONTYPE$ $SERVICEDESC$ $SERVICESTATE$" >> {work}/out/notify.log
}}
define contact{{
    contact_name                    admin
    host_notification_period        24x7
    service_notification_period     24x7
    host_notification_options       d,u,r
    service_notification_options    w,u,c,r
    host_notification_commands      notify
    service_notification_commands   notify
}}
define host{{
    host_name               e2e-host
    address                 127.0.0.1
    check_command           state!host
    check_interval          2
    retry_interval          1
    max_check_attempts      2
    check_period            24x7
    notification_period     24x7
    notification_interval   0
    contacts                admin
}}
"""

SERVICE = """
define service{{
    host_name               e2e-host
    service_description     {name}
    check_command           state!{name}
    check_interval          2
    retry_interval          1
    max_check_attempts      2
    check_period            24x7
    notification_period     24x7
    notification_interval   0
    notification_options    w,u,c,r
    contacts                admin
    {options}
}}
"""
DAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


def free_ports(count):
    """Below the ones that the system chooses itself: between now and the start of a daemon,
    it could give its port to another one, for a connection or a queue"""
    ports = []
    for port in random.sample(range(10000, 32000), 1000):
        try:
            socket.create_server(("127.0.0.1", port)).close()
        except OSError:
            continue
        ports.append(port)
        if len(ports) == count:
            return ports
    raise RuntimeError("no free port")


class HighAvailability(Smoke):
    title = "high availability"
    # Name of each daemon -> its kind. It is the order of the start
    daemons = {
        "scheduler-master": "scheduler", "scheduler-spare": "scheduler",
        "poller-active": "poller", "poller-passive": "poller",
        "reactionner-passive": "reactionner", "broker-master": "broker",
        "receiver-master": "receiver",
        "arbiter-master": "arbiter", "arbiter-spare": "arbiter",
    }
    spares = ("scheduler-spare", "arbiter-spare")
    # The services, with their options
    monitored = {"Flip": "", "Remote": "poller_tag passive", "Passive": "active_checks_enabled 0"}
    # Texts of the errors that this test makes: a request to a daemon that we have just killed,
    # or that has another secret
    expected_errors = ("Connection error to", "our shared secret")

    def __init__(self, args):
        args.port_offset, args.tls = 0, False
        super().__init__(args)
        names = [*self.daemons, "livestatus", "livestatus_b"]
        self.ports = dict(zip(names, free_ports(len(names))))
        # The commands that were already sent, see applied
        self.sent = set()
        # The daemons that do not answer
        self.lost = set()
        self.secret_file = "shared_secret"

    # ------------------------------------------------------------------ setup
    def render(self):
        for directory in ("etc", "log", "out", "var", *("run/" + name for name in self.daemons)):
            (self.work / directory).mkdir(parents=True, exist_ok=True)
        values = {"work": self.work, "livestatus": self.ports["livestatus"],
                  "livestatus_b": self.ports["livestatus_b"],
                  "plugins": E2E / "plugins",
                  "modules": self.args.modules_dir or ROOT / "modules",
                  "days": "\n    ".join("%s 00:00-24:00" % day for day in DAYS)}
        links = ["define realm{\n realm_name All\n default 1\n}\n"]
        template = (E2E / "etc" / "daemons" / "daemon.ini.in").read_text(encoding="utf-8")
        for name, kind in self.daemons.items():
            properties = PROPERTIES.get(name) or PROPERTIES[kind]
            link = LINK.format(port=self.ports[name], spare=int(name in self.spares))
            links.append("define %s{\n    %s_name %s%s    %s\n}\n" % (
                kind, kind, name, link, properties.format(name=name)))
            if kind == "arbiter":
                self.write("etc/%s.cfg" % name, MAIN.format(name=name, **values))
                continue
            text = template.replace("workdir=@WORK@/run", "workdir=@WORK@/run/" + name)
            for key, value in {"@ROLE@d.log": name + ".log", "@ROLE@": kind,
                               "@PORT@": str(self.ports[name]), "@WORK@": str(self.work),
                               "@TLS@": "use_ssl=0",
                               "@MODULES_DIR@": str(values["modules"])}.items():
                text = text.replace(key, value)
            self.write("etc/%s.ini" % name, text)
        self.write("etc/daemons.cfg", "".join(links))
        self.write("etc/modules.cfg", MODULES.format(**values))
        self.objects = OBJECTS.format(**values)
        self.render_services(self.monitored)
        self.create_secret()

    def render_services(self, services):
        self.write("etc/objects.cfg", self.objects + "".join(
            SERVICE.format(name=name, options=options) for name, options in services.items()))

    def write(self, path, text):
        (self.work / path).write_text(text, encoding="utf-8")

    def command(self, name):
        exe = self.program("shinken-" + self.daemons[name])
        if self.daemons[name] == "arbiter":
            return exe + ["-c", "%s/%s.cfg" % (self.etc, name), "-n", name]
        return exe + ["-c", "%s/%s.ini" % (self.etc, name)]

    def env(self):
        return {**super().env(), "SHINKEN_SHARED_SECRET_FILE": str(self.work / self.secret_file)}

    # ---------------------------------------------------------------- helpers
    def kill(self, name):
        self.log("kill -9 %s" % name)
        os.killpg(self.procs[name].pid, signal.SIGKILL)
        self.procs[name].wait(10)
        return time.monotonic()

    def freeze(self, *names):
        """They do not answer any more, as if their machine was lost"""
        self.log("SIGSTOP %s" % ", ".join(names))
        for name in names:
            os.killpg(self.procs[name].pid, signal.SIGSTOP)
        self.lost.update(names)

    def read(self, path):
        path = self.work / path
        return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""

    def log_count(self, name, text):
        return self.read("log/%s.log" % name).count(text)

    def ask(self, name, path):
        """Send a request as another daemon would do. Return the answer"""
        request = urllib.request.Request(self.url(name, path), headers={
            "X-Shinken-Token": self.read("shared_secret").strip()})
        with urllib.request.urlopen(request, timeout=3) as answer:
            return json.loads(answer.read().decode("utf-8"))

    def managed(self, name):
        """The ids of the configurations that a daemon manages, with their flavors"""
        return {int(key): flavor for key, flavor in self.ask(name, "what_i_managed").items()}

    def leader(self):
        """The scheduler that has the configuration. The satellites must follow it"""
        managed = {name: self.managed(name) for name, kind in self.daemons.items()
                   if kind != "arbiter" and self.running(name) and name not in self.lost}
        leaders = [name for name, confs in managed.items() if confs and "scheduler" in name]
        if len(leaders) != 1:
            return None
        workers = [name for name, confs in managed.items() if confs == managed[leaders[0]]]
        # A single broker works, it can be the spare one
        nb_brokers = len([name for name in workers if "broker" in name])
        idle = [name for name in managed
                if name not in workers and "scheduler" not in name and "broker" not in name]
        return leaders[0] if nb_brokers == 1 and not idle else None

    def running(self, name):
        return self.procs[name].poll() is None

    def notified(self, name):
        """The number of notifications for the problem of a service"""
        return self.read("out/notify.log").splitlines().count("PROBLEM %s CRITICAL" % name)

    def checks_since(self, date, *names):
        """The checks of these services ran after this date, a few times"""
        ran = [line.split()[1] for line in self.read("out/checks.log").splitlines()
               if int(line.split()[0]) > date]
        return all(ran.count(name) >= 2 for name in names)

    def send(self, name, command):
        """Write an external command in the named pipe of an arbiter or a receiver"""
        line = "[%d] %s\n" % (time.time(), command)

        def written():
            fd = os.open(self.work / "run" / name / "nagios.cmd", os.O_WRONLY | os.O_NONBLOCK)
            try:
                return os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        if not self.wait_for(written, 20, 0.2):
            raise RuntimeError("no reader for the named pipe of %s" % name)

    def passive_result(self, name, output):
        self.send(name, "PROCESS_SERVICE_CHECK_RESULT;e2e-host;Passive;0;%s" % output)

    def check(self, name, *steps):
        """Each step is (description, predicate, timeout). Stop at the first that fails"""
        done = []
        for description, predicate, timeout in steps:
            start = time.monotonic()
            if not self.wait_for(predicate, timeout, 0.2):
                self.record(name, False, "after %d s: %s (%s)" % (
                    timeout, description, getattr(Smoke, "last_error", "")))
                return False
            done.append("%s (%.1f s)" % (description, time.monotonic() - start))
        self.record(name, True, "; ".join(done))
        return True

    def service(self, name):
        return self.services().get(name) or {}

    # ----------------------------------------------------------------- checks
    def check_start(self):
        for name in self.daemons:
            self.start(name)
        if not self.check(
                "start",
                ("the daemons answer", lambda: all(map(self.ping, self.daemons)), 30),
                ("scheduler-master leads", lambda: self.leader() == "scheduler-master", 20),
                ("the checks run", lambda: self.checks_since(0, "host", "Flip", "Remote"), 20),
                ("the broker shows them", lambda: self.service("Remote").get("checked"), 20),
                ("the spare arbiter has the configuration", lambda: "e2e-host" in str(
                    self.ask("arbiter-spare", "get_objects_properties?table=hosts")), 10),
                ("the receiver routes a command", lambda: self.applied(
                    "receiver-master", "by the receiver"), 30)):
            return False
        self.state("Flip", 2)
        return self.check("notify", ("the passive reactionner notifies a problem",
                                     lambda: self.read("out/notify.log"), 30))

    def applied(self, name, output):
        """Send a passive result, once, and look if it is applied"""
        if output not in self.sent:
            self.sent.add(output)
            self.passive_result(name, output)
        return self.service("Passive").get("output") == output

    def checks_run(self, *names):
        """All the checks run again, from now on"""
        date = int(time.time())
        return bool(self.wait_for(lambda: self.checks_since(date, *names), 20, 0.3))

    def check_scheduler(self):
        self.send("arbiter-master",
                  "ACKNOWLEDGE_SVC_PROBLEM;e2e-host;Flip;1;0;1;admin;before the failover")
        retention = self.work / "var" / "retention.dat"
        if not self.wait_for(lambda: self.service("Flip").get("ack"), 20, 0.3):
            self.record("scheduler", False, "the acknowledgement was not applied")
            return
        self.send("arbiter-master", "SAVE_STATE_INFORMATION")
        if not self.wait_for(retention.exists, 20, 0.3):
            self.record("scheduler", False, "the retention was not saved")
            return
        killed = self.kill("scheduler-master")
        self.passive_result("arbiter-master", "during the failover")
        if not self.check(
                "scheduler",
                ("the spare leads", lambda: self.leader() == "scheduler-spare", 20),
                ("the command sent in the meantime is applied",
                 lambda: self.service("Passive")["output"] == "during the failover", 20),
                ("the acknowledgement is kept", lambda: self.service("Flip")["ack"], 20),
                ("the checks run", lambda: self.checks_run("host", "Flip", "Remote"), 20)):
            return
        self.log("scheduler failover done in %.1f s" % (time.monotonic() - killed))
        notifications = self.read("out/notify.log").splitlines()
        count = sum(self.log_count(name, "CHECK: e2e-host;Passive;0;during the failover")
                    for name in ("scheduler-master", "scheduler-spare"))
        self.record("only once", len(notifications) == 1 and count == 1,
                    "%d notification for one problem, command run %d time"
                    % (len(notifications), count))

    def check_return(self):
        self.start("scheduler-master")
        self.send("arbiter-master", "SCHEDULE_SVC_DOWNTIME;e2e-host;Remote;%d;%d;1;0;3600;admin;x"
                  % (time.time(), time.time() + 3600))
        self.check(
            "return",
            ("the scheduler answers", lambda: self.ping("scheduler-master"), 20),
            ("it waits", lambda: self.managed("scheduler-master") == {}, 15),
            ("nothing moves during 8 s", lambda: self.stays("scheduler-spare", 8), 9),
            ("a downtime is applied", lambda: self.service("Remote")["downtime"], 20))

    def stays(self, name, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.leader() != name:
                raise RuntimeError("the leader is now %s" % self.leader())
            time.sleep(0.5)
        return True

    def check_arbiter(self):
        self.kill("arbiter-master")
        self.check(
            "arbiter",
            ("the spare leads", lambda: self.log_count("arbiter-spare", "take the lead"), 20),
            ("one scheduler leads", self.leader, 30),
            ("it applies the commands", lambda: self.applied(
                "arbiter-spare", "by the spare arbiter"), 30),
            ("the acknowledgement is kept", lambda: self.service("Flip")["ack"], 20),
            ("the downtime is kept", lambda: self.service("Remote")["downtime"], 20),
            ("the checks run", lambda: self.checks_run("host", "Flip", "Remote"), 20))

    def check_master(self):
        self.render_services({**self.monitored, "Added": ""})
        waits = self.log_count("arbiter-spare", "Waiting for master death")
        self.start("arbiter-master")
        self.check(
            "master",
            ("the new service is checked", lambda: self.checks_since(0, "Added"), 40),
            ("one scheduler leads", self.leader, 30),
            ("the spare arbiter waits", lambda: self.log_count(
                "arbiter-spare", "Waiting for master death") > waits, 20),
            ("the master applies the commands", lambda: self.applied(
                "arbiter-master", "by the master"), 30),
            ("the acknowledgement is kept", lambda: self.service("Flip")["ack"], 20),
            ("the downtime is kept", lambda: self.service("Remote")["downtime"], 20),
            ("the checks run", lambda: self.checks_run("host", "Flip", "Remote", "Added"), 20),
            ("nothing moves during 8 s", lambda: self.stays(self.leader(), 8), 9),
            ("the spare arbiter still waits", lambda: self.log_count(
                "arbiter-spare", "take the lead") == 1, 1))

    def check_hang(self):
        self.freeze("poller-active")
        try:
            time.sleep(3)
            ok = self.check(
                "hang",
                ("the arbiter still works", lambda: self.applied(
                    "arbiter-master", "while the poller hangs"), 15),
                ("the other poller too", lambda: self.checks_run("Remote"), 20))
        finally:
            os.killpg(self.procs["poller-active"].pid, signal.SIGCONT)
            self.lost.clear()
        if ok:
            self.check("recovery", ("the poller works again",
                                    lambda: self.checks_run("host", "Flip"), 40))

    def check_secret(self):
        """It answers to the ping, but nobody can work with it"""
        name = self.leader()
        other = ({"scheduler-master", "scheduler-spare"} - {name}).pop()
        self.stop(name, 10)
        self.write("other_secret", "another-secret-of-the-same-length\n")
        (self.work / "other_secret").chmod(0o600)
        self.secret_file = "other_secret"
        self.start(name)
        self.secret_file = "shared_secret"
        self.lost.add(name)
        self.check(
            "secret",
            ("the scheduler is back without the right secret", lambda: self.ping(name), 20),
            ("the other one leads", lambda: self.leader() == other, 30),
            ("the checks run", lambda: self.checks_run("host", "Flip", "Remote"), 20))
        self.stop(name, 10)
        self.lost.clear()
        self.start(name)
        self.check(
            "repaired",
            ("the scheduler answers", lambda: self.ping(name), 20),
            ("it waits", lambda: self.leader() == other, 20))

    def check_stop(self):
        # As systemd: all the processes of the daemons, workers and modules included
        start = time.monotonic()
        for name in self.daemons:
            os.killpg(self.procs[name].pid, signal.SIGTERM)
        self.wait_for(lambda: not any(map(self.running, self.daemons)), 15, 0.1)
        duration = time.monotonic() - start
        wrong = ["%s: status %s" % (name, self.procs[name].poll()) for name in self.daemons
                 if self.procs[name].poll() != 0]
        self.record("stop", not wrong, "; ".join(wrong) or
                    "SIGTERM stops the %d daemons, in %.1f s" % (len(self.daemons), duration))

    def check_logs(self):
        problems = []
        for path in sorted((self.work / "log").glob("*.log")):
            lines = path.read_text(errors="replace").splitlines()
            problems += ["%s: %s" % (path.stem, line) for line in lines
                         if ("ERROR" in line or "Traceback" in line or "CRITICAL:" in line)
                         and not any(text in line for text in self.expected_errors)]
            if len(lines) > 1000:
                problems.append("%s: %d lines" % (path.stem, len(lines)))
        for problem in problems[:20]:
            self.log(problem)
        self.record("logs", not problems, "%d unexpected errors" % len(problems))

    # ------------------------------------------------------------------- main
    def run(self):
        self.log("%s, workdir %s" % (self.title, self.work))
        self.render()
        start = time.monotonic()
        try:
            if self.check_start():
                self.check_failovers()
                self.check_stop()
                self.check_logs()
        finally:
            for name in reversed(self.daemons):
                self.stop(name, 10)
        self.log("done in %d s" % (time.monotonic() - start))
        return self.report()

    def check_failovers(self):
        self.check_scheduler()
        self.check_return()
        self.check_arbiter()
        self.check_master()
        self.check_hang()
        self.check_secret()


class TwoMachines(HighAvailability):
    title = "two machines"
    daemons = {"%s-%s" % (kind, machine): kind for kind in (
        "scheduler", "poller", "reactionner", "broker", "arbiter") for machine in "ab"}
    spares = ("scheduler-b", "broker-b", "arbiter-b")
    monitored = {"Before": "", "During": "", "After": ""}

    def check_problem(self, name, *steps):
        """The service has a problem from now on: it is notified, after these steps"""
        self.state(name, 2)
        return self.check(name.lower(), *steps, ("the checks run", lambda: self.checks_run(
            "host", *self.monitored), 20), (
                "the problem is notified", lambda: self.notified(name), 20))

    def check_start(self):
        for name in self.daemons:
            self.start(name)
        return self.check_problem(
            "Before",
            ("the daemons answer", lambda: all(map(self.ping, self.daemons)), 30),
            ("the machine a leads", lambda: self.leader() == "scheduler-a", 20))

    def check_failovers(self):
        # The spare scheduler must know that the first problem was notified
        date, retention = time.time(), self.work / "var" / "retention.dat"
        self.send("arbiter-a", "SAVE_STATE_INFORMATION")
        if not self.wait_for(lambda: retention.stat().st_mtime > date, 20, 0.3):
            self.record("retention", False, "not saved")
            return
        machine_a = [name for name in self.daemons if name.endswith("-a")]
        self.freeze(*machine_a)
        self.ports["livestatus"], port = self.ports["livestatus_b"], self.ports["livestatus"]
        self.check_problem(
            "During",
            ("the spare arbiter leads", lambda: self.log_count("arbiter-b", "take the lead"), 20),
            ("the machine b does everything", lambda: self.leader() == "scheduler-b", 60),
            ("its broker shows the services", lambda: self.service("During")["checked"], 40))
        for name in machine_a:
            self.kill(name)
            self.start(name)
        self.lost.clear()
        self.ports["livestatus"] = port
        self.check_problem(
            "After",
            ("the machine a leads", lambda: self.leader() == "scheduler-a", 40),
            ("its broker shows the services", lambda: self.service("During")["checked"], 20))
        # The time to notify a problem again
        time.sleep(10)
        counts = {name: self.notified(name) for name in self.monitored}
        self.record("once", set(counts.values()) == {1}, "notifications: %s" % counts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--workdir", help="Directory for configuration, logs and state "
                                          "(default: new temporary directory)")
    parser.add_argument("--modules-dir", help="Shinken modules directory (default: modules/)")
    parser.add_argument("--installed", action="store_true",
                        help="Run the shinken-* commands from PATH instead of bin/")
    parser.add_argument("--keep", action="store_true", help="Keep the workdir on success")
    args = parser.parse_args(argv)
    status = HighAvailability(args).run()
    if args.workdir:
        args.workdir += "/two-machines"
    return TwoMachines(args).run() or status


if __name__ == "__main__":
    sys.exit(main())
