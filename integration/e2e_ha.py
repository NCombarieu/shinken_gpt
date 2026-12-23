#!/usr/bin/env python3
"""End-to-end test of the high availability: run nine real Shinken daemons and
kill the ones that lead.

Two arbiters and two schedulers (one spare of each), two pollers (one is passive,
the scheduler connects to it), a passive reactionner, a broker and a receiver. All
of them listen on free ports of 127.0.0.1, with short timeouts.

Checks (each reported PASS/FAIL, exit code 1 if any fails):

1. start      the masters lead, the spares wait, the checks and the notifications run
2. scheduler  kill -9 the active scheduler: the spare takes over, with the retention;
              a command sent in the meantime is applied, only once
3. return     the killed scheduler is back: it waits, nothing moves
4. arbiter    kill -9 the master arbiter: the spare takes over
5. master     the master is back with a new configuration: it is loaded by the running
              daemons, and the spare arbiter goes back to sleep
6. hang       a poller that does not answer any more does not block the arbiter
7. stop       SIGTERM stops all the daemons in a few seconds, as systemd sends it
8. logs       no error and no traceback in the logs

Usage (from a source checkout or with Shinken installed)::

    python3 integration/e2e_ha.py
    python3 integration/e2e_ha.py --installed --keep
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import sys
import time
import urllib.request

from e2e_smoke import E2E, ROOT, Smoke

# Name of each daemon -> its kind. It is the order of the start
DAEMONS = {
    "scheduler-master": "scheduler", "scheduler-spare": "scheduler",
    "poller-active": "poller", "poller-passive": "poller",
    "reactionner-passive": "reactionner", "broker-master": "broker",
    "receiver-master": "receiver",
    "arbiter-master": "arbiter", "arbiter-spare": "arbiter",
}
SPARES = ("scheduler-spare", "arbiter-spare")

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
    "poller-active": "min_workers 1\n max_workers 2",
    "poller-passive": "min_workers 1\n max_workers 2\n passive 1\n poller_tags passive",
    "reactionner": "min_workers 1\n max_workers 2\n passive 1",
    "broker": "manage_arbiters 1\n modules livestatus",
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
SERVICES = {"Flip": "", "Remote": "poller_tag passive", "Passive": "active_checks_enabled 0"}

DAYS = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


def free_ports(count):
    socks = [socket.create_server(("127.0.0.1", 0)) for _ in range(count)]
    ports = [sock.getsockname()[1] for sock in socks]
    for sock in socks:
        sock.close()
    return ports


class HighAvailability(Smoke):
    title = "high availability"
    # Texts of the errors that this test makes: a request to a daemon that we have just killed
    expected_errors = ("Connection error to",)

    def __init__(self, args):
        args.port_offset, args.tls = 0, False
        super().__init__(args)
        self.ports = dict(zip([*DAEMONS, "livestatus"], free_ports(len(DAEMONS) + 1)))

    # ------------------------------------------------------------------ setup
    def render(self):
        for directory in ("etc", "log", "out", "var", *("run/" + name for name in DAEMONS)):
            (self.work / directory).mkdir(parents=True, exist_ok=True)
        values = {"work": self.work, "livestatus": self.ports["livestatus"],
                  "plugins": E2E / "plugins",
                  "modules": self.args.modules_dir or ROOT / "modules",
                  "days": "\n    ".join("%s 00:00-24:00" % day for day in DAYS)}
        links = ["define realm{\n realm_name All\n default 1\n}\n"]
        template = (E2E / "etc" / "daemons" / "daemon.ini.in").read_text(encoding="utf-8")
        for name, kind in DAEMONS.items():
            properties = PROPERTIES.get(name) or PROPERTIES[kind]
            links.append("define %s{\n    %s_name %s%s    %s\n}\n" % (
                kind, kind, name, LINK.format(port=self.ports[name], spare=int(name in SPARES)),
                properties.format(name=name)))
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
        self.render_services(SERVICES)
        self.create_secret()

    def render_services(self, services):
        self.write("etc/objects.cfg", self.objects + "".join(
            SERVICE.format(name=name, options=options) for name, options in services.items()))

    def write(self, path, text):
        (self.work / path).write_text(text, encoding="utf-8")

    def command(self, name):
        exe = self.program("shinken-" + DAEMONS[name])
        if DAEMONS[name] == "arbiter":
            return exe + ["-c", "%s/%s.cfg" % (self.etc, name), "-n", name]
        return exe + ["-c", "%s/%s.ini" % (self.etc, name)]

    # ---------------------------------------------------------------- helpers
    def kill(self, name):
        self.log("kill -9 %s" % name)
        os.killpg(self.procs[name].pid, signal.SIGKILL)
        self.procs[name].wait(10)
        return time.monotonic()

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
        leaders = [name for name in ("scheduler-master", "scheduler-spare")
                   if self.running(name) and self.managed(name)]
        if len(leaders) != 1:
            return None
        flavors = self.managed(leaders[0])
        for name, kind in DAEMONS.items():
            if kind not in ("scheduler", "arbiter") and self.managed(name) != flavors:
                return None
        return leaders[0]

    def running(self, name):
        return self.procs[name].poll() is None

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
        for name in DAEMONS:
            self.start(name)
        if not self.check(
                "start",
                ("the daemons answer", lambda: all(map(self.ping, DAEMONS)), 30),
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
        self.render_services({**SERVICES, "Added": ""})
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
        self.log("SIGSTOP poller-active")
        os.killpg(self.procs["poller-active"].pid, signal.SIGSTOP)
        try:
            time.sleep(3)
            ok = self.check(
                "hang",
                ("the arbiter still works", lambda: self.applied(
                    "arbiter-master", "while the poller hangs"), 15),
                ("the other poller too", lambda: self.checks_run("Remote"), 20))
        finally:
            os.killpg(self.procs["poller-active"].pid, signal.SIGCONT)
        if ok:
            self.check("recovery", ("the poller works again",
                                    lambda: self.checks_run("host", "Flip"), 40))

    def check_stop(self):
        # As systemd: all the processes of the daemons, workers and modules included
        start = time.monotonic()
        for name in DAEMONS:
            os.killpg(self.procs[name].pid, signal.SIGTERM)
        self.wait_for(lambda: not any(map(self.running, DAEMONS)), 15, 0.1)
        duration = time.monotonic() - start
        wrong = ["%s: status %s" % (name, self.procs[name].poll()) for name in DAEMONS
                 if self.procs[name].poll() != 0]
        self.record("stop", not wrong, "; ".join(wrong) or
                    "SIGTERM stops the nine daemons, in %.1f s" % duration)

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
        self.log("workdir %s" % self.work)
        self.sent = set()
        self.render()
        start = time.monotonic()
        try:
            if self.check_start():
                self.check_scheduler()
                self.check_return()
                self.check_arbiter()
                self.check_master()
                self.check_hang()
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
    return HighAvailability(parser.parse_args(argv)).run()


if __name__ == "__main__":
    sys.exit(main())
