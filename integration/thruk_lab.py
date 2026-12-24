#!/usr/bin/env python3
"""Uses a real Thruk connected to Shinken, as an administrator does with his browser.

Launched by thruk-lab.sh, that starts the containers and removes them. Every command is
sent with the form of Thruk, then its effect is read in Livestatus.

Checks (each reported PASS/FAIL, exit code 1 if any fails):

1. start      Thruk shows the four hosts and the four services, in their states
2. pages      the pages of the menu, without any error
3. searches   regular expression, accents, group, custom variable; exports JSON and Excel
4. commands   acknowledgement, downtime, comment, forced check, passive result,
              notifications of a service then of all; each has its effect
5. contact    a contact sees his objects only, and commands them only
6. reload     asked from Thruk with a new host: it appears, the acknowledgement and the
              downtime stay, and the pages are never empty
7. logs       no error of Livestatus in the logs of the broker, nor in the ones of Thruk
8. read only  allow_commands 0, applied as doc/admin/26-livestatus.md says: a command is refused
"""

from __future__ import annotations

import html
import http.cookiejar
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlencode

URL = "https://localhost:18443/demo/thruk/"
LIVESTATUS = ("127.0.0.1", 15001)
ERROR = re.compile(r'class="?error(?:Message|Description)[^>]*>\s*([^<]+)|failed to connect')
SERVICES = [["lab-gw", "Passif"], ["lab-web", "Critique"], ["lab-web", "Disque été"],
            ["lab-web", "HTTP"]]
# A service is named by its host and its description
CRITICAL = {"host": "lab-web", "service": "Critique"}
WARNING = {"host": "lab-web", "service": "Disque été"}
PASSIVE = {"host": "lab-gw", "service": "Passif"}

PAGES = """
cgi-bin/tac.cgi
cgi-bin/status.cgi?style=hostdetail&host=all
cgi-bin/status.cgi?style=detail&host=all
cgi-bin/status.cgi?style=combined&hst_s0_hoststatustypes=12&svc_s0_servicestatustypes=28
cgi-bin/status.cgi?style=hostoverview
cgi-bin/status.cgi?style=hostsummary
cgi-bin/status.cgi?style=hostgrid
cgi-bin/status.cgi?style=serviceoverview
cgi-bin/status.cgi?style=servicesummary
cgi-bin/status.cgi?style=servicegrid
cgi-bin/status.cgi?style=perfmap&host=all
cgi-bin/minemap.cgi
cgi-bin/outages.cgi
cgi-bin/extinfo.cgi?type=0
cgi-bin/extinfo.cgi?type=1&host=lab-web
cgi-bin/extinfo.cgi?type=2&host=lab-web&service=Disque+%C3%A9t%C3%A9
cgi-bin/extinfo.cgi?type=3
cgi-bin/extinfo.cgi?type=4
cgi-bin/extinfo.cgi?type=5&hostgroup=lab
cgi-bin/extinfo.cgi?type=6
cgi-bin/extinfo.cgi?type=7
cgi-bin/extinfo.cgi?type=8&servicegroup=lab-sites
cgi-bin/config.cgi?type=hosts
cgi-bin/config.cgi?type=services
cgi-bin/config.cgi?type=contacts
cgi-bin/config.cgi?type=contactgroups
cgi-bin/config.cgi?type=hostgroups
cgi-bin/config.cgi?type=servicegroups
cgi-bin/config.cgi?type=timeperiods
cgi-bin/config.cgi?type=commands
cgi-bin/showlog.cgi
cgi-bin/history.cgi?host=all
cgi-bin/notifications.cgi
cgi-bin/avail.cgi?host=lab-down&timeperiod=last24hours&backtrack=4
cgi-bin/avail.cgi?service=all&timeperiod=last24hours&backtrack=4
cgi-bin/trends.cgi?host=lab-down&timeperiod=last24hours&backtrack=4
cgi-bin/summary.cgi?report=1&displaytype=1&timeperiod=last24hours&limit=25
cgi-bin/bp.cgi
cgi-bin/reports2.cgi
cgi-bin/panorama.cgi
r/hosts
r/services
r/logs?limit=100
r/processinfo
""".split()


def livestatus(query):
    """The rows of the answer. An error is not JSON, and stops the lab"""
    with socket.create_connection(LIVESTATUS, timeout=30) as sock:
        sock.sendall(("%s\nOutputFormat: json\n\n" % query).encode())
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as answer:
            return json.loads(answer.read())


def service(target, columns):
    return livestatus("GET services\nColumns: %s\nFilter: host_name = %s\nFilter: description = %s"
                      % (columns, target["host"], target["service"]))[0]


def wait_for(condition, timeout=30):
    """The first true value of the condition, or its last one"""
    deadline = time.monotonic() + timeout
    while not (value := condition()) and time.monotonic() < deadline:
        time.sleep(0.5)
    return value


class Browser:
    """A user of Thruk, who logs in with the form"""

    def __init__(self, context, login, password):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.get("cgi-bin/login.cgi")
        page = self.get("cgi-bin/login.cgi", login=login, password=password, submit="Login",
                        referer="")
        self.logged_in = self.status == 200 and 'name="password"' not in page

    def get(self, path, **fields):
        """The page, or the answer to the form when fields are given. A report takes time:
        Thruk shows a page that waits for it"""
        data = urlencode(fields).encode() if fields else None
        try:
            answer = self.opener.open(URL + path, data, timeout=60)
        except urllib.error.HTTPError as err:
            answer = err
        except urllib.error.URLError as err:
            self.status = 0
            return str(err)
        with answer:
            self.status, self.body = answer.getcode(), answer.read()
        page = self.body.decode("utf-8", "replace")
        job = re.search(r"job\.cgi\?job=(\w+)", page) if "please stand by" in page else None
        if job:
            time.sleep(1)
            return self.get("cgi-bin/job.cgi?job=" + job.group(1))
        return page

    def problem(self, path):
        page = self.get(path)
        error = ERROR.search(page)
        if self.status != 200 or error:
            return "%s: %s %s" % (path, self.status, error.group(0) if error else "")
        return None

    def table(self, search):
        """The lines of a status page, by its JSON export"""
        page = self.get("cgi-bin/status.cgi?entries=all&view_mode=json&" + search)
        try:
            return json.loads(page)
        except ValueError:
            return []

    def command(self, number, target, **changes):
        """Fill the form of the command and send it. True when Thruk says that it is sent"""
        path = "cgi-bin/cmd.cgi?" + urlencode({"cmd_typ": number, **target})
        page = self.get(path)
        fields = {}
        for tag in re.findall(r"<input[^>]*>", page):
            # onchange="if (this.checked)..." does not check the box
            tag = re.sub(r"""\son\w+=("[^"]*"|'[^']*')""", "", tag)
            field = {name.lower(): html.unescape(value) for name, value
                     in re.findall(r"""([\w-]+)\s*=\s*["']([^"']*)["']""", tag)}
            if "name" in field and (field.get("type") not in ("checkbox", "radio", "submit")
                                    or re.search(r"\bchecked\b", tag)):
                fields[field["name"]] = field.get("value", "on")
        if "CSRFtoken" not in fields:
            return False
        page = self.get("cgi-bin/cmd.cgi", **{**fields, **changes, "cmd_mod": 2})
        return "successfully submitted" in page


class Lab:

    def __init__(self, name, work):
        self.name, self.work = name, Path(work)
        self.results: list[bool] = []

    def check(self, name, good, detail=""):
        self.results.append(bool(good))
        print("%s  %-46s %s" % ("PASS" if good else "FAIL", name, detail if not good else ""),
              flush=True)

    def podman(self, container, *command):
        return subprocess.run(["podman", "exec", "%s-%s" % (self.name, container), *command],
                              check=True, capture_output=True, text=True, errors="replace").stdout

    def command(self, name, number, target, effect, **changes):
        sent = self.admin.command(number, target, **changes)
        self.check(name, sent and wait_for(effect), "the form says %s" % sent)

    # ------------------------------------------------------------------ checks
    def start(self):
        def answers():
            try:
                context = ssl.create_default_context(
                    cadata=self.podman("thruk", "cat", "/etc/ssl/certs/ssl-cert-snakeoil.pem"))
                self.context = context
                self.admin = Browser(context, "omdadmin", os.environ["THRUK_PASSWORD"])
                return self.admin.logged_in
            except (OSError, subprocess.CalledProcessError):
                return False
        self.check("start: the administrator logs in", wait_for(answers, 120))

        def states():
            hosts = {row["name"]: row["state"]
                     for row in self.admin.table("style=hostdetail&hostgroup=lab")
                     if row["has_been_checked"]}
            services = {row["description"]: row["state"]
                        for row in self.admin.table("style=detail&hostgroup=lab")
                        if row["has_been_checked"]}
            self.seen = hosts, services
            return self.seen == ({"lab-gw": 0, "lab-web": 0, "lab-down": 1, "lab-behind": 2},
                                 {"HTTP": 0, "Disque été": 1, "Critique": 2})
        self.check("start: hosts and services in their states", wait_for(states, 120), self.seen)

    def pages(self):
        problems = [problem for problem in map(self.admin.problem, PAGES) if problem]
        self.check("pages: %d without error" % len(PAGES), not problems, "\n".join(problems))
        page = self.admin.get("cgi-bin/history.cgi?host=lab-down")
        self.check("pages: the history has the alert", "PING CRITICAL" in page)

    def searches(self):
        def names(search):
            return sorted([row["host_name"], row["description"]] if "host_name" in row
                          else row["name"] for row in self.admin.table(search))
        for title, style, field, operator, value, expected in (
                ("regular expression", "hostdetail", "host", "~", "^lab-(web|down)$",
                 ["lab-down", "lab-web"]),
                ("accents and case", "detail", "service", "~", "ÉTÉ", SERVICES[2:3]),
                ("host group", "detail", "hostgroup", "=", "lab", SERVICES),
                ("service group", "detail", "servicegroup", "=", "lab-sites", SERVICES[3:]),
                ("custom variable", "hostdetail", "custom variable", "=", "Besançon", ["lab-web"]),
                ("output", "detail", "plugin output", "~", "espace.réduit", SERVICES[2:3])):
            search = urlencode({"style": style, "dfl_s0_type": field, "dfl_s0_op": operator,
                                "dfl_s0_value": value, "dfl_s0_val_pre": "SITE"})
            found = names(search)
            self.check("searches: " + title, found == expected, found)
        self.admin.get("cgi-bin/status.cgi?style=detail&host=all&view_mode=xls")
        self.check("searches: Excel export",
                   self.admin.status == 200 and "Disque été".encode("utf-16-le") in self.admin.body)

    def commands(self):
        self.command("commands: acknowledge", 34, CRITICAL,
                     lambda: service(CRITICAL, "acknowledged") == [1],
                     com_data="vu, réparé demain")
        page = self.admin.get("cgi-bin/extinfo.cgi?type=2&" + urlencode(CRITICAL))
        self.check("commands: Thruk shows the acknowledgement", "vu, réparé demain" in page)
        self.command("commands: downtime of a host", 55, {"host": "lab-down"},
                     lambda: livestatus("GET hosts\nColumns: name\n"
                                        "Filter: scheduled_downtime_depth = 1") == [["lab-down"]],
                     com_data="travaux d'été")

        self.command("commands: downtime of a service", 56, WARNING,
                     lambda: service(WARNING, "scheduled_downtime_depth") == [1],
                     com_data="disque remplacé")
        for number in service(WARNING, "downtimes")[0]:
            self.command("commands: delete this downtime", 79, {"down_id": number},
                         lambda: service(WARNING, "scheduled_downtime_depth") == [0])

        def comments():
            return livestatus("GET comments\nColumns: id author comment\n"
                              "Filter: host_name = lab-gw\nFilter: entry_type = 1")
        self.command("commands: comment", 1, {"host": "lab-gw"},
                     lambda: [row[1:] for row in comments()] == [["omdadmin", "à revoir"]],
                     com_data="à revoir")
        for number, _, _ in comments():
            self.command("commands: delete this comment", 2, {"com_id": number},
                         lambda: not comments())

        before = service(WARNING, "last_check")
        # 1 s, the precision of last_check
        time.sleep(1)
        self.command("commands: forced check", 7, WARNING,
                     lambda: service(WARNING, "last_check") > before, force_check="on")
        self.command("commands: passive result", 30, PASSIVE,
                     lambda: service(PASSIVE, "state plugin_output") == [2, "reçu en été"],
                     plugin_state=2, plugin_output="reçu en été")
        for name, number, value in (("disable", 23, 0), ("enable", 22, 1)):
            self.command("commands: %s notifications of a service" % name, number, WARNING,
                         lambda value=value: service(WARNING, "notifications_enabled") == [value])
        for name, number, value in (("disable", 11, 0), ("enable", 12, 1)):
            self.command("commands: %s all notifications" % name, number, {},
                         lambda value=value: livestatus(
                             "GET status\nColumns: enable_notifications") == [[value]])

    def contact(self):
        password = secrets.token_hex(16)
        subprocess.run(["podman", "exec", "-i", "-u", "demo", self.name + "-thruk", "htpasswd",
                        "-i", "/omd/sites/demo/etc/htpasswd", "lab-user"],
                       input=password, text=True, check=True, capture_output=True)
        user = Browser(self.context, "lab-user", password)
        hosts = [row["name"] for row in user.table("style=hostdetail&host=all")]
        self.check("contact: sees his host only", hosts == ["lab-web"], hosts)
        self.check("contact: cannot command an other host",
                   not user.command(1, {"host": "lab-gw"}, com_data="refusé"))
        self.check("contact: commands his host",
                   user.command(1, {"host": "lab-web"}, com_data="accepté"))
        # By the contact, that has no alias
        written = wait_for(lambda: livestatus("GET comments\nColumns: host_name author comment\n"
                                              "Filter: entry_type = 1"))
        self.check("contact: his comment, and no other",
                   written == [["lab-web", "lab-user", "accepté"]], written)

    def reload(self):
        with open(self.work / "etc" / "hosts" / "thruk-lab.cfg", "a", encoding="utf-8") as cfg:
            cfg.write("\ndefine host {\n    use             thruk-lab-host\n"
                      "    host_name       lab-new\n    address         192.0.2.5\n"
                      "    check_command   thruk-lab!0!PING OK\n}\n")
        sizes = set()
        done = threading.Event()

        def look():
            while not done.wait(0.5):
                sizes.add(len(self.admin.table("style=detail&hostgroup=lab")))
        watcher = threading.Thread(target=look)

        def new_host():
            return livestatus("GET hosts\nColumns: state\nFilter: name = lab-new\n"
                              "Filter: has_been_checked = 1") == [[0]]
        sent = self.admin.command(13, {})
        watcher.start()
        try:
            self.check("reload: the new host is checked", wait_for(new_host, 90), sent)
        finally:
            done.set()
            watcher.join()
        self.check("reload: the pages stay complete", sizes == {len(SERVICES)}, sizes)
        self.check("reload: the acknowledgement stays", service(CRITICAL, "acknowledged") == [1])
        self.check("reload: the downtime stays", livestatus(
            "GET hosts\nColumns: name\nFilter: scheduled_downtime_depth = 1") == [["lab-down"]])
        page = self.admin.get("cgi-bin/status.cgi?style=hostdetail&host=all")
        self.check("reload: Thruk shows the new host", "lab-new" in page)

    def logs(self):
        log = self.podman("broker", "cat", "/var/log/shinken/brokerd.log")
        errors = [line for line in log.splitlines()
                  if re.search(r"ERROR|WARNING.*\[Livestatus.* Query\]", line)]
        self.check("logs: nothing wrong in the ones of the broker", not errors, "\n".join(errors))
        log = self.podman("thruk", "cat", "/omd/sites/demo/var/log/thruk.log")
        errors = [line for line in log.splitlines() if "[ERROR]" in line]
        self.check("logs: no error in the ones of Thruk", not errors, "\n".join(errors))

    def read_only(self):
        module = self.work / "etc" / "modules" / "livestatus.cfg"
        text = module.read_text(encoding="utf-8")
        module.write_text(re.sub(r"(?m)^(\s*allow_commands\s+)1$", r"\g<1>0", text),
                          encoding="utf-8")
        self.podman("arbiter", "shinken-reload")
        subprocess.run(["podman", "restart", self.name + "-broker"], check=True,
                       capture_output=True)

        def answer():
            try:
                with socket.create_connection(LIVESTATUS, timeout=5) as sock:
                    sock.sendall(b"COMMAND [%d] ADD_HOST_COMMENT;lab-gw;1;lab;refused\n"
                                 b"ResponseHeader: fixed16\n\n" % time.time())
                    sock.shutdown(socket.SHUT_WR)
                    return sock.makefile("rb").read(3).decode()
            except OSError as err:
                return str(err)
        self.check("read only: a command is refused",
                   wait_for(lambda: answer() == "403", 150), answer())


def main():
    lab = Lab(*sys.argv[1:])
    begin = time.monotonic()
    try:
        for step in (lab.start, lab.pages, lab.searches, lab.commands, lab.contact, lab.reload,
                     lab.logs, lab.read_only):
            step()
    except Exception:
        traceback.print_exc()
        lab.results.append(False)
    failed = lab.results.count(False)
    print("%d checks, %d failed, %d s" % (len(lab.results), failed, time.monotonic() - begin))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
