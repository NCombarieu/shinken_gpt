#!/usr/bin/env python3
"""End-to-end test of the retention: run real Shinken daemons, with several schedulers that
have the same retention file, as in the containers.

One arbiter, two schedulers and a spare one, a poller, a reactionner and a broker. All of them
listen on free ports of 127.0.0.1, with short timeouts. All the hosts are down, and each one
has a downtime, an acknowledgement and a comment that must never be lost.

Checks (each reported PASS/FAIL, exit code 1 if any fails):

1. start      each scheduler has a part of the hosts, their problems are notified, and a
              comment is deleted by its number without the ones of the other scheduler
2. stop       SIGTERM to the two schedulers in the same second, then start them, five times
3. spare      kill -9 one of them: the spare one has its hosts, with their states
4. return     the arbiter restarts, and gives them to the first one again
5. removal    the other one leaves the configuration: its hosts move, with their states
6. addition   it comes back: some hosts move again, with what the users have just added
7. once       each problem was notified exactly once
8. stop       SIGTERM stops all the daemons in a few seconds
9. logs       no unexpected error in the logs

Usage (from a source checkout or with Shinken installed)::

    python3 integration/e2e_retention.py
    python3 integration/e2e_retention.py --installed --keep
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import sys
import time

from e2e_ha import HighAvailability

HOSTS = ["host-%d" % number for number in range(1, 9)]
SCHEDULERS = ("scheduler-one", "scheduler-two")


class Retention(HighAvailability):
    title = "retention"
    daemons = {
        "scheduler-one": "scheduler", "scheduler-two": "scheduler",
        "scheduler-spare": "scheduler", "poller-master": "poller",
        "reactionner-master": "reactionner", "broker-master": "broker",
        "arbiter-master": "arbiter",
    }
    spares = ("scheduler-spare",)
    monitored = {name: "" for name in HOSTS}

    # ------------------------------------------------------------------ setup
    def render_services(self, services):
        """Several hosts, instead of the services of a single one"""
        commands, host = self.objects.replace(
            "$SERVICEDESC$ $SERVICESTATE$", "$HOSTNAME$ $HOSTSTATE$").split("define host{")
        self.write("etc/objects.cfg", commands + "".join(
            "define host{" + host.replace("e2e-host", name).replace("state!host", "state!" + name)
            for name in services))

    def change_schedulers(self, *removed):
        """Edit the configuration and restart the arbiter, as an administrator does"""
        text = self.all_daemons
        for name in removed:
            text = re.sub(r"define scheduler\{\s+scheduler_name %s\s[^}]*\}\n" % name, "", text)
        self.write("etc/daemons.cfg", text)
        self.stop("arbiter-master", 20)
        self.start("arbiter-master")

    # ---------------------------------------------------------------- helpers
    def notified(self, name):
        return self.read("out/notify.log").splitlines().count("PROBLEM %s DOWN" % name)

    def send_for_each(self, command):
        for name in HOSTS:
            self.send("arbiter-master", command % name)

    def shown(self, comments):
        """Livestatus shows each host with its problem and this number of comments"""
        rows = self.livestatus("GET hosts\nColumns: name state state_type acknowledged "
                               "scheduled_downtime_depth comments")
        wrong = [row for row in rows if row[1:5] != [1, 1, 1, 1] or len(row[5]) != comments]
        if wrong or sorted(row[0] for row in rows) != HOSTS:
            raise RuntimeError("shown: %s" % (wrong or [row[0] for row in rows]))
        return True

    def share(self, *names):
        """These schedulers have all the configurations, one each"""
        managed = {name: len(self.managed(name)) for name in self.procs
                   if self.daemons[name] == "scheduler" and self.running(name)}
        if managed != {name: int(name in names) for name in managed} or not set(names) <= set(
                managed):
            raise RuntimeError("configurations: %s" % managed)
        return True

    def check_states(self, name, schedulers, comments, seconds=40):
        """These schedulers check all the hosts, and still know what happened"""
        date = int(time.time())
        return self.check(
            name,
            ("%s work" % " and ".join(schedulers), lambda: self.share(*schedulers), seconds),
            ("the checks run", lambda: self.checks_since(date, *HOSTS), 40),
            ("nothing is lost", lambda: self.shown(comments), 20))

    # ----------------------------------------------------------------- checks
    def check_start(self):
        self.all_daemons = self.read("etc/daemons.cfg")
        for name in HOSTS:
            self.state(name, 2)
        for name in self.daemons:
            if name not in self.spares:
                self.start(name)
        if not self.check(
                "start",
                ("the schedulers share the hosts", lambda: self.share(*SCHEDULERS), 30),
                ("the problems are notified", lambda: all(map(self.notified, HOSTS)), 40)):
            return False
        self.send_for_each("SCHEDULE_HOST_DOWNTIME;%%s;%d;%d;1;0;3600;admin;works" % (
            time.time(), time.time() + 3600))
        self.send_for_each("ACKNOWLEDGE_HOST_PROBLEM;%s;1;0;1;admin;seen")
        self.send_for_each("ADD_HOST_COMMENT;%s;1;admin;a note")
        return self.check("commands", ("the commands are applied", lambda: self.shown(3), 30)) \
            and self.check_numbers()

    def check_numbers(self):
        """The two schedulers receive the command, with only the number of the comment"""
        def notes():
            rows = self.livestatus("GET comments\nColumns: host_name comment_id\n"
                                   "Filter: comment = a note")
            return dict(rows)
        before = notes()
        self.send("arbiter-master", "DEL_HOST_COMMENT;%d" % before.pop(HOSTS[0]))
        self.wait_for(lambda: HOSTS[0] not in notes(), 20)
        time.sleep(3)  # the time that the other scheduler needs to do the same
        after = notes()
        self.record("numbers", after == before, "comments: %s, expected: %s" % (after, before))
        self.send("arbiter-master", "ADD_HOST_COMMENT;%s;1;admin;a note" % HOSTS[0])
        return after == before and self.check(
            "new comment", ("it is added", lambda: self.shown(3), 20))

    def check_common_stop(self):
        for number in range(1, 6):
            for name in SCHEDULERS:
                os.killpg(self.procs[name].pid, signal.SIGTERM)
            self.wait_for(lambda: not any(map(self.running, SCHEDULERS)), 30, 0.05)
            for name in SCHEDULERS:
                self.start(name)
            if not self.check_states("stop %d" % number, SCHEDULERS, 3):
                return False
        return True

    def check_spare(self):
        self.send("arbiter-master", "SAVE_STATE_INFORMATION")
        time.sleep(3)
        self.kill("scheduler-one")
        self.check_states("spare", ("scheduler-spare", "scheduler-two"), 3)

    def check_return(self):
        self.start("scheduler-one")
        self.wait_for(lambda: self.ping("scheduler-one"), 20, 0.2)
        self.change_schedulers()
        self.check_states("return", SCHEDULERS, 3)

    def check_removal(self):
        self.stop("scheduler-two", 20)
        self.change_schedulers("scheduler-two")
        self.check_states("removal", ("scheduler-one",), 3)

    def check_addition(self):
        self.start("scheduler-two")
        self.wait_for(lambda: self.ping("scheduler-two"), 20, 0.2)
        self.send_for_each("ADD_HOST_COMMENT;%s;1;admin;another note")
        if self.check("comment", ("the comments are added", lambda: self.shown(4), 20)):
            self.change_schedulers()
            self.check_states("addition", SCHEDULERS, 4)

    def check_failovers(self):
        kept = self.check_common_stop()
        self.start("scheduler-spare")
        if kept:
            self.check_spare()
            self.check_return()
            self.check_removal()
            self.check_addition()
        counts = {name: self.notified(name) for name in HOSTS}
        self.record("once", set(counts.values()) == {1}, "notifications: %s" % counts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--workdir", help="Directory for configuration, logs and state "
                                          "(default: new temporary directory)")
    parser.add_argument("--modules-dir", help="Shinken modules directory (default: modules/)")
    parser.add_argument("--installed", action="store_true",
                        help="Run the shinken-* commands from PATH instead of bin/")
    parser.add_argument("--keep", action="store_true", help="Keep the workdir on success")
    return Retention(parser.parse_args(argv)).run()


if __name__ == "__main__":
    sys.exit(main())
