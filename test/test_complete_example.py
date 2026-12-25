"""doc/exemples/fromagerie-vauquelin: it loads, nothing is missing, and it does what it says."""
import json
import os
import re
import runpy
import shlex
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest
from shinken_test import ShinkenTest, time_hacker

from shinken.macroresolver import MacroResolver
from shinken.objects.config import Config

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "doc/tools"))
import reference_texts as texts  # noqa: E402

EXAMPLE = ROOT / "doc/exemples/fromagerie-vauquelin"
README = (EXAMPLE / "README.md").read_text(encoding="utf-8")


def read_objects(*paths):
    """The ``define`` blocks of the example, by type, without the ones of etc/"""
    config = Config()
    config.read_config_silent = 1
    objects = config.read_config_buf(config.read_config([str(path) for path in paths]))
    return {kind: [block for block in blocks
                   if os.path.normpath(block.get("imported_from", ["?"])[0]).startswith(str(EXAMPLE))]
            for kind, blocks in objects.items()}


def load_like_the_arbiter(*paths):
    conf = Config()
    conf.read_config_silent = 1
    raw_objects = conf.read_config_buf(conf.read_config([str(path) for path in paths]))
    for kind in ("arbiter", "module"):
        conf.create_objects_for_type(raw_objects, kind)
    conf.early_arbiter_linking()
    conf.create_objects(raw_objects)
    conf.load_triggers()
    for step in ("linkify_templates", "apply_inheritance", "explode", "apply_implicit_inheritance",
                 "fill_default", "remove_templates", "override_properties", "linkify",
                 "apply_dependencies", "explode_global_conf", "create_business_rules",
                 "create_business_rules_dependencies", "is_correct"):
        getattr(conf, step)()
    return conf


BLOCKS = read_objects(EXAMPLE / "shinken.cfg")
DISCOVERY = read_objects(EXAMPLE / "decouverte/discovery.cfg")


# The files

def test_the_arbiter_accepts_it(tmp_path):
    """As the command of README.md, with the directories of a checkout"""
    (tmp_path / "local.cfg").write_text(
        f"modules_dir={ROOT}/modules\nworkdir={tmp_path}\nlock_file={tmp_path}/arbiter.pid\n"
        f"local_log={tmp_path}/arbiter.log\n")
    (tmp_path / "secret").write_text("only-for-this-check-32-characters")
    (tmp_path / "secret").chmod(0o600)
    result = subprocess.run(
        [sys.executable, str(ROOT / "bin/shinken-arbiter"), "-v", "-n", "arbiter-lyon",
         "-c", str(EXAMPLE / "shinken.cfg"), "-c", str(tmp_path / "local.cfg")],
        env={**os.environ, "PYTHONPATH": str(ROOT),
             "SHINKEN_SHARED_SECRET_FILE": str(tmp_path / "secret")},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=50)
    assert result.returncode == 0, result.stdout
    assert "Things look okay" in result.stdout
    assert not [line for line in result.stdout.splitlines()
                if re.search("WARNING|ERROR|CRITICAL|Traceback", line)]


def test_every_type_of_object_has_an_example():
    kinds = {kind for kind, blocks in [*BLOCKS.items(), *DISCOVERY.items()] if blocks}
    assert set(Config.types_creations) - kinds == set()


def test_every_directive_is_known():
    """An unknown directive is only a warning, and a macro if it starts with _"""
    unknown = []
    for kind, blocks in [*BLOCKS.items(), *DISCOVERY.items()]:
        if kind not in Config.types_creations:
            continue
        known = set(Config.types_creations[kind][0].properties)
        known |= {"use", "name", "register", "definition_order", "imported_from"}
        for block in blocks:
            for directive in block:
                # The other lines of a period are dates: the arbiter reports the ones that it
                # does not understand. The ones of a rule are filters on what was found. A module
                # has its own options.
                if (directive not in known and not directive.startswith("_")
                        and kind not in ("timeperiod", "discoveryrule", "discoveryrun", "module")):
                    unknown.append((kind, directive, block["imported_from"]))
    assert unknown == []


def test_every_option_of_a_module_is_known():
    options = {module["type"]: {name for names, _, _ in module["params"]
                                for name in names.split(", ")} for module in texts.MODULES}
    for block in BLOCKS["module"]:
        assert set(block) - options[block["module_type"][0]] <= {
            "module_name", "module_type", "modules", "imported_from"}, block["module_name"]


def test_every_parameter_is_known():
    names = re.findall(r"(?m)^(\w+)=", (EXAMPLE / "shinken.cfg").read_text(encoding="utf-8"))
    assert set(names) - set(Config.properties) <= {"cfg_dir", "triggers_dir"}


def test_every_custom_macro_is_used():
    """The mistake that nothing else shows: _DISQES for _DISQUES"""
    text = "".join(path.read_text(encoding="utf-8") for path in EXAMPLE.rglob("*")
                   if path.is_file() and path.suffix != ".md")
    text += "".join(path.read_text(encoding="utf-8") for path in (ROOT / "etc").rglob("*.cfg"))
    unused = [(kind, name) for kind, blocks in BLOCKS.items() for block in blocks
              for name in block if name.startswith("_") and not name.startswith("_!")
              and not re.search(r"\$_%s%s\b|duplicate_foreach +%s\b|_CONTACT%s\b"
                                % (kind.upper().replace("MACROMODULATION", "HOST"), name[1:],
                                   name, name[1:]), text)]
    assert unused == []


# README.md

def rows():
    """The use cases: what it is, the directives to look for, the file, the page"""
    table = README.partition("| Cas d'usage |")[2].partition("\n\n")[0]
    for line in table.splitlines()[2:]:
        cells = tuple(cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1])
        if cells[1]:  # not the title of a part
            yield cells


def test_every_use_case_of_the_readme_is_in_its_file():
    found = 0
    files = set()
    for case, directives, where, page in rows():
        file = EXAMPLE / re.search(r"\((.*?)\)", where).group(1)
        text = "\n".join(line for line in file.read_text(encoding="utf-8").splitlines()
                         if not line.lstrip().startswith("#"))
        words = re.findall(r"`([^`]+)`", directives)
        assert words, case
        assert [word for word in words
                if not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(word.replace("\\|", "|")),
                                 text)] == [], case
        assert re.search(r"\]\(\.\./\.\./(admin|exploitation)/", page), case
        files.add(file)
        found += 1
    assert found >= 82
    assert files >= {path for path in EXAMPLE.rglob("*") if path.suffix in (".cfg", ".trig")}


def test_the_certificate_has_the_address_of_each_daemon():
    text = (EXAMPLE / "objets/10-realms-daemons.cfg").read_text(encoding="utf-8")
    addresses = set(re.findall(r"(?m)^    address +(\S+)", text))
    addresses |= set(re.findall(r"=([\d.]+):\d+", text))
    command = re.search(r"deploy/gen-certs\.sh((?:[ \n\\]+[\d.]+)+)", README).group(1)
    assert set(command.replace("\\", " ").split()) == addresses


def test_a_copy_in_etc_reads_the_supplied_files():
    """The sed of README.md"""
    regex, new = re.search(r"sed -i -E 's#(.*?)#(.*?)#'", README).groups()
    for name in ("shinken.cfg", "decouverte/discovery.cfg"):
        text = re.sub(regex, new, (EXAMPLE / name).read_text(encoding="utf-8"))
        folders = re.findall(r"(?m)^cfg_dir=(.*/etc/.*)$", text)
        assert folders and all(re.match(r"/etc/shinken/\w", folder) for folder in folders), name


def test_each_file_names_its_page_of_the_guide():
    for path in [*EXAMPLE.rglob("*.cfg"), *EXAMPLE.rglob("*.trig")]:
        pages = re.findall(r"doc/\S+?\.md", path.read_text(encoding="utf-8"))
        assert pages, path
        assert [page for page in pages if not (ROOT / page).is_file()] == [], path


def test_the_scripts_are_the_ones_of_the_commands():
    text = (EXAMPLE / "objets/40-commandes.cfg").read_text(encoding="utf-8")
    scripts = {path.name for path in (EXAMPLE / "scripts").iterdir() if path.is_file()}
    assert set(re.findall(r"\$LOCALPLUGINSDIR\$/(\S+)", text)) == scripts
    assert len(scripts) <= 6
    assert set(re.findall(r"(?m)^\| `(\w+\.\w+)` \|", README)) == scripts
    assert all(os.access(EXAMPLE / "scripts" / name, os.X_OK) for name in scripts)


def test_metrics_for_graphite():
    assert run_script("envoyer_metriques.py", "metriques.example.org:2003", "1799000000",
                      "srv-web-01", "Temps d'accueil", "time=0.12s;1;3 'état = 1'=-2;;; vide=U") == (
        "shinken.srv-web-01.Temps_d_accueil.time 0.12 1799000000\n"
        "shinken.srv-web-01.Temps_d_accueil.état_1 -2 1799000000\n")
    # Shinken removes the quotes of the names
    assert run_script("envoyer_metriques.py", "metriques.example.org:2003", "1", "srv", "Disques",
                      "used=91%;80;90 vide=U C: used=5e-3;1;2") == (
        "shinken.srv.Disques.used 91 1\nshinken.srv.Disques.C_used 5e-3 1\n")
    # Without a measure, no connection
    assert run_script("envoyer_metriques.py", "metriques.example.org:2003", "1", "a", "b", "") == ""


def test_an_external_command_has_only_one_line():
    sent = run_script("commande_externe.py", "ADD_SVC_COMMENT", "a", "b", "1", "x", "un\ndeux")
    assert re.fullmatch(r"COMMAND \[\d+\] ADD_SVC_COMMENT;a;b;1;x;un deux\n\n", sent)


@pytest.mark.parametrize("service", (None, "MySQL"))
def test_the_ticket(tmp_path, service):
    (tmp_path / "token").write_text("jeton-de-test\n")
    macros = {"NAGIOS_NOTIFICATIONTYPE": "PROBLEM", "NAGIOS_HOSTNAME": "srv-bdd-01",
              "NAGIOS_HOSTALIAS": "Base de données", "NAGIOS_HOSTSTATE": "DOWN",
              "NAGIOS_HOSTOUTPUT": "muet", "NAGIOS__CONTACTFILE_ATTENTE": "exploitation"}
    if service:
        macros.update({"NAGIOS_SERVICEDESC": service, "NAGIOS_SERVICESTATE": "CRITICAL",
                       "NAGIOS_SERVICEOUTPUT": "refusé"})
    with mock.patch("urllib.request.urlopen") as urlopen:
        run_script("ouvrir_ticket.py", "https://tickets.example.org/api", str(tmp_path / "token"),
                   environment=macros)
    request = urlopen.call_args.args[0]
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer jeton-de-test"
    ticket = json.loads(request.data)
    assert (ticket["cle"], ticket["etat"], ticket["texte"], ticket["file"]) == (
        ("srv-bdd-01/MySQL", "CRITICAL", "refusé", "exploitation") if service
        else ("srv-bdd-01", "DOWN", "muet", "exploitation"))


def test_the_sms(tmp_path):
    def send(number, text):
        return subprocess.run([str(EXAMPLE / "scripts/envoyer_sms.sh"), number, text],
                              env={"PATH": os.environ["PATH"], "SMS_SPOOL": str(tmp_path)},
                              stderr=subprocess.PIPE, timeout=20).returncode

    assert send("+33000000000", 'PROBLEM a/b "$(id)" CRITICAL') == 0
    message, = tmp_path.iterdir()
    assert not message.name.endswith(".LOCK")
    assert message.read_text() == 'To: 33000000000\n\nPROBLEM a/b "$(id)" CRITICAL\n'
    assert send("null", "text") == 1
    assert len(list(tmp_path.iterdir())) == 1


def test_apache_is_restarted_only_once(tmp_path):
    ssh = tmp_path / "ssh"
    ssh.write_text('#!/bin/sh\necho "$*"\n')
    ssh.chmod(0o755)

    def react(*state):
        return subprocess.run(
            [str(EXAMPLE / "scripts/relancer_apache.sh"), *state, "supervision@192.0.2.21", "/key"],
            env={"PATH": "%s:%s" % (tmp_path, os.environ["PATH"])}, stdout=subprocess.PIPE,
            text=True, timeout=20, check=True).stdout

    assert react("CRITICAL", "SOFT", "2").endswith(" supervision@192.0.2.21 relancer-apache\n")
    for state in (("CRITICAL", "SOFT", "1"), ("WARNING", "SOFT", "2"), ("CRITICAL", "HARD", "3"),
                  ("OK", "SOFT", "2")):
        assert react(*state) == ""


def test_hosts_made_from_the_inventory(tmp_path):
    """The command of discovery.cfg; the arbiter accepts what it writes"""
    result = subprocess.run(
        [sys.executable, str(ROOT / "bin/shinken-discovery"), "-o", str(tmp_path),
         "-c", str(EXAMPLE / "decouverte/discovery.cfg"),
         "-m", "INVENTAIRE=%s" % (EXAMPLE / "decouverte/inventaire.txt")],
        env={**os.environ, "PYTHONPATH": str(ROOT)}, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=50)
    assert result.returncode == 0, result.stdout
    assert {path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*.cfg")} == {
        "srv-web-04/srv-web-04.cfg", "srv-impression-01/srv-impression-01.cfg",
        "srv-impression-01/Impression.cfg"}
    conf = load_like_the_arbiter(EXAMPLE / "shinken.cfg", *sorted(tmp_path.rglob("*.cfg")))
    assert conf.conf_is_correct
    host = conf.hosts.find_by_name("srv-web-04")
    assert {group.get_name() for group in host.hostgroups} == {
        "frontaux", "linux", "production", "tous-serveurs"}
    # It gets the services of its groups, and enters the business rules
    assert {"HTTPS", "Charge", "Frontal complet"} <= {s.service_description for s in host.services}
    rule = conf.services.find_srv_by_name_and_hostname("metier", "Au moins deux frontaux")
    assert "srv-web-04/HTTPS" in {o.get_full_name() for o in rule.business_rule.list_all_elements()}


# Who does what

SATURDAY = (2027, 1, 9, 12)
MONDAY = (2027, 1, 11, 10)
ADMINS = {"exploitation", "tickets"}
TEAMS = ADMINS | {"astreinte"}


def warp(year, month, day, hour):
    time_hacker.time_warp(time.mktime((year, month, day, hour, 0, 0, 0, 0, -1)) - time.time())


def run_script(name, *arguments, environment=()):
    """Run a Python script here, with the time of the test. Return what it sent"""
    sent = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def sendall(self, data):
            sent.append(data)

        def shutdown(self, _how):
            pass

        def recv(self, _size):
            return b""

    with (mock.patch.object(sys, "argv", [name, *arguments]),
          mock.patch.dict(os.environ, environment),
          mock.patch("socket.create_connection", return_value=Connection())):
        runpy.run_path(str(EXAMPLE / "scripts" / name))
    return b"".join(sent).decode()


class ExampleTest(ShinkenTest):
    """The configuration in one scheduler, with invented results"""

    def setUp(self):
        self.addCleanup(time_hacker.set_real_time)
        time_hacker.set_my_time()
        warp(*MONDAY)
        self.setup_with_file(str(EXAMPLE / "shinken.cfg"))

    def host(self, name):
        return self.sched.hosts.find_by_name(name)

    def service(self, name):
        """service("srv-web-01/HTTPS")"""
        found = self.sched.services.find_srv_by_name_and_hostname(*name.split("/"))
        self.assertIsNotNone(found, name)
        return found

    def names(self, objects):
        return sorted(o.get_full_name() for o in objects)

    def command(self, item, command=None):
        return MacroResolver().resolve_command(command or item.check_command,
                                               item.get_data_for_checks())

    def launched(self, item):
        """The check that the scheduler would start now"""
        item.launch_check(time.time())
        return item.actions[-1].command

    def item(self, name):
        return self.service(name) if "/" in name else self.host(name)

    def results(self, *results, times=1, sleep=True):
        """results(("srv-web-01/HTTPS", 2, "text")): the same results several times"""
        items = [[self.item(name), code, output] for name, code, output in results]
        self.scheduler_loop(times, items, do_sleep=sleep, verbose=False)

    def compute(self, *names):
        """Compute business rules twice: the first state may be the one of an impact"""
        for _ in range(2):
            for name in names:
                self.item(name).launch_check(time.time(), force=True)
            self.results(sleep=False)
            self.results(sleep=False)
            self.results()

    def send(self, *arguments):
        """An external command, with the script of the example"""
        self.sched.run_external_command(run_script("commande_externe.py", *arguments)
                                        .partition("COMMAND ")[2].strip())
        self.results(sleep=False)
        self.results(sleep=False)

    def lines(self, pattern):
        """The lines of the log that match, then forget them"""
        for brok in self.sched.broks:
            if brok.type == "log":
                brok.prepare()
        found = [brok.data["log"].split("] ", 1)[1].strip() for brok in self.sched.broks
                 if brok.type == "log" and re.search(pattern, brok.data["log"])]
        self.clear_logs()
        return found

    def notified(self, name):
        """The contacts that got a notification for this host or service"""
        kind = "SERVICE" if "/" in name else "HOST"
        pattern = "%s NOTIFICATION: [^;]*;%s;" % (kind, re.escape(name.replace("/", ";")))
        return {line.split(": ", 1)[1].split(";")[0] for line in self.lines(pattern)}


class TestDaemons(ExampleTest):

    def test_which_scheduler_gets_which_host(self):
        shares = {}
        for realm in self.conf.realms:
            for number, part in realm.confs.items():
                scheduler = self.dispatcher.nominal_schedulers[number]
                shares[scheduler.get_name()] = {host.host_name for host in part.hosts}
        self.assertEqual(set(shares), {"scheduler-lyon-1", "scheduler-lyon-2", "scheduler-annecy"})
        self.assertEqual(shares["scheduler-annecy"], {"rt-annecy-01", "sw-annecy-01",
                                                      "srv-annecy-01"})
        # All that is linked to the shop stays together, the rest goes to the other one
        self.assertEqual(shares["scheduler-lyon-1"], {
            "rt-lyon-01", "sw-lyon-01", "srv-web-01", "srv-web-02", "srv-web-03", "srv-bdd-01",
            "srv-erp-01", "srv-paie-01", "srv-fichiers-01", "metier", "grappe-boutique"})
        self.assertEqual(shares["scheduler-lyon-2"], {
            "sw-recette-01", "srv-recette-01", "srv-ancien-01", "srv-deploi-01", "srv-dmz-01",
            "api-commandes", "sonde-camion-01"})

    def test_which_daemons_serve_a_realm(self):
        def names(daemons):
            return {daemon.get_name() for daemon in daemons}

        lyon, annecy = (self.conf.realms.find_by_name(name)
                        for name in ("Siege-Lyon", "Usine-Annecy"))
        self.assertEqual(names(lyon.schedulers),
                         {"scheduler-lyon-1", "scheduler-lyon-2", "scheduler-secours"})
        self.assertEqual(names(annecy.schedulers), {"scheduler-annecy"})
        self.assertEqual(names(lyon.potential_pollers),
                         {"poller-lyon", "poller-dmz", "poller-outils"})
        self.assertEqual(names(annecy.potential_pollers), {"poller-annecy"})
        self.assertEqual(names(lyon.potential_brokers), {"broker-central", "broker-secours"})
        self.assertEqual(names(annecy.potential_brokers),
                         {"broker-central", "broker-secours", "broker-annecy"})
        self.assertEqual(names(lyon.potential_reactionners), {
            "reactionner-principal", "reactionner-secours", "reactionner-modem-sms"})
        self.assertEqual(names(annecy.potential_reactionners),
                         names(lyon.potential_reactionners) | {"reactionner-annecy"})
        # Each daemon that Lyon needs has a spare, or another one that does the same work
        spares = {daemon.get_name() for kind in ("arbiters", "schedulers", "reactionners", "brokers")
                  for daemon in getattr(self.conf, kind) if daemon.spare}
        self.assertEqual(spares, {"arbiter-secours", "scheduler-secours", "reactionner-secours",
                                  "broker-secours"})
        # The daemons of Lyon and of Annecy do not use the same address for the workshop
        poller = self.conf.pollers.find_by_name("poller-annecy")
        self.assertTrue(poller.passive)
        self.assertEqual(poller.address, "203.0.113.131")
        for local in (self.conf.schedulers.find_by_name("scheduler-annecy"),
                      self.conf.brokers.find_by_name("broker-annecy")):
            self.assertEqual(local.satellitemap["poller-annecy"],
                             {"address": "198.51.100.6", "port": 7771})


class TestStatic(ExampleTest):

    def test_templates(self):
        base = self.host("srv-bdd-01")
        self.assertEqual({group.get_name() for group in base.hostgroups},
                         {"linux", "production", "tous-serveurs"})
        self.assertEqual({contact.contact_name for contact in base.contacts},
                         {"exploitation", "tickets", "direction"})
        self.assertEqual((base.business_impact, base.customs["_SITE"]), (4, "Lyon"))
        self.assertEqual({contact.contact_name for contact in self.host("srv-recette-01").contacts},
                         {"exploitation"})
        for service in self.host("srv-recette-01").services:
            self.assertEqual(({contact.contact_name for contact in service.contacts},
                              service.notification_period.get_name()),
                             ({"exploitation"}, "workhours"), service.get_full_name())
        annecy = self.host("srv-annecy-01")
        self.assertEqual(annecy.customs["_SITE"], "Annecy")
        self.assertIn("atelier", {contact.contact_name for contact in annecy.contacts})
        # definition_order: the address of the first definition
        self.assertEqual(self.host("srv-paie-01").address, "192.0.2.33")
        self.assertEqual(self.host("srv-web-02").notes, "Baie B3")
        self.assertEqual(self.service("srv-bdd-01/MySQL").icon_image, "base.png")
        probe = self.host("sonde-camion-01")
        self.assertEqual((probe.state, probe.output), ("DOWN", "Camion pas encore vu"))
        # Without a template, the service has the contacts and the reminders of its host
        cache = self.service("srv-web-01/Cache Varnish")
        self.assertEqual(cache.contacts, self.host("srv-web-01").contacts)
        self.assertEqual(cache.notification_interval, 1440)

    def test_which_services(self):
        def of(name):
            return {service.service_description for service in self.host(name).services}

        def hosts(description):
            return {service.host.host_name for service in self.sched.services
                    if service.service_description == description}

        self.assertEqual(of("srv-ancien-01"), {"Charge"})
        self.assertEqual(of("srv-recette-01"), {"Charge", "Swap", "Espace racine", "Latence"})
        self.assertNotIn("Swap", of("srv-erp-01"))
        self.assertEqual({name for name in of("srv-erp-01") if name.startswith("Disque")},
                         {"Disque systeme", "Disque erp"})
        self.assertEqual(self.service("srv-erp-01/Charge").max_check_attempts, 7)
        self.assertEqual(self.service("srv-bdd-01/Charge").max_check_attempts, 3)
        self.assertEqual(self.service("srv-erp-01/Disque erp").check_interval, 30)
        self.assertEqual(hosts("Horloge"), {"srv-web-01", "srv-web-02", "srv-web-03", "srv-bdd-01",
                                            "srv-paie-01", "srv-annecy-01"})
        self.assertEqual(hosts("Latence"), {
            "srv-web-01", "srv-web-02", "srv-web-03", "srv-bdd-01", "srv-erp-01", "srv-paie-01",
            "srv-fichiers-01", "srv-recette-01", "srv-deploi-01", "srv-annecy-01"})
        ports = {"10101", "10102", "10104", "10121", "10122", "10123", "10124"}
        self.assertEqual(of("sw-annecy-01"), {"Uptime SNMP"} | {"%s %s" % (kind, port) for port in ports
                                                               for kind in ("Port", "Débit")})
        speed = self.service("sw-annecy-01/Débit 10122")
        self.assertIn("sw-annecy-01/Port 10122", {dep[0].get_full_name()
                                                  for dep in speed.act_depend_of})

    def test_commands(self):
        def line(name):
            return self.command(self.service(name))

        self.assertIn("-c check_disk -a 10% 5% /srv/mysql", line("srv-bdd-01/Disque donnees"))
        self.assertIn("-c check_disk -a 15% 8% /", line("srv-bdd-01/Espace racine"))
        self.send("CHANGE_CUSTOM_HOST_VAR", "srv-bdd-01", "_DISK_WARN", "30%")
        self.assertIn("-c check_disk -a 30% 8% /", line("srv-bdd-01/Espace racine"))
        self.assertIn(" -o 1.3.6.1.2.1.31.1.1.1.15.10122 -w 1000: -c 100:",
                      line("sw-annecy-01/Débit 10122"))
        self.assertIn(" -w 10000: ", line("sw-annecy-01/Débit 10124"))
        self.assertIn("-a 192.0.2.31 3306", line("srv-erp-01/Accès à la base"))
        self.results(("srv-bdd-01", 0, "up"), ("srv-bdd-01/MySQL", 1, "lent"))
        self.assertTrue(line("srv-paie-01/Base de données").endswith(
            '/check_dummy 1 "MySQL est WARNING (site Lyon)"'), line("srv-paie-01/Base de données"))
        self.assertIn("-u 'https://api.example.org/etat?detail=1' -k 'file.longueur' -w 50 -c 200",
                      line("api-commandes/File des commandes"))
        self.assertIn(" -a 203.0.113.20", line("rt-lyon-01/Nom de la boutique"))
        # The macros are all known: none is left empty nor written as is
        for item in [*self.sched.hosts, *self.sched.services]:
            if item.check_command is not None and not item.got_business_rule:
                self.assertNotIn("$", self.command(item), item.get_full_name())

    def test_who_runs_what(self):
        self.assertEqual(self.service("srv-dmz-01/SMTP sécurisé").poller_tag, "dmz")
        erp = self.service("srv-erp-01/Administration ERP").check_command
        self.assertEqual((erp.poller_tag, erp.timeout), ("administration-erp", 90))
        self.assertEqual(self.sched.commands.find_by_name("notifier-hote-sms").reactionner_tag,
                         "sms")
        self.assertEqual(self.service("srv-annecy-01/Température des caves").priority, 10)

    def test_groups(self):
        def members(group):
            return set(self.names(self.sched.servicegroups.find_by_name(group).members))
        shop = {"srv-web-01/HTTPS", "srv-web-02/HTTPS", "srv-web-03/HTTPS", "srv-bdd-01/MySQL"}
        self.assertEqual(members("boutique"), shop)
        self.assertEqual(members("metiers"),
                         shop | {"metier/Boutique en ligne", "metier/Prise de commande"})

    def test_periods(self):
        def valid(period, *when):
            when = time.mktime((*when, 0, 0, 0, 0, -1)[:9])
            return self.sched.timeperiods.find_by_name(period).is_time_valid(when)

        self.assertTrue(valid("production-usine", 2027, 1, 11, 10, 0))
        self.assertFalse(valid("production-usine", 2027, 1, 9, 10, 0))    # saturday
        self.assertFalse(valid("production-usine", 2027, 5, 7, 10, 0))    # the day added by hand
        self.assertFalse(valid("production-usine", 2027, 7, 14, 10, 0))   # jours-feries-fr
        self.assertFalse(valid("production-usine", 2027, 8, 10, 10, 0))
        self.assertTrue(valid("expedition", 2027, 1, 9, 10, 0))
        self.assertFalse(valid("expedition", 2027, 8, 14, 10, 0))
        self.assertTrue(valid("expedition", 2027, 1, 11, 12, 30))
        self.assertFalse(valid("expedition", 2027, 1, 18, 12, 30))        # every 14 days
        self.assertTrue(valid("maintenance-erp", 2027, 1, 10, 3, 0))      # second sunday
        self.assertFalse(valid("maintenance-erp", 2027, 1, 17, 3, 0))
        self.assertTrue(valid("maintenance-erp", 2027, 2, 28, 23, 0))     # last day of the month


class TestStates(ExampleTest):

    def test_modulations(self):
        packing = self.service("srv-annecy-01/Emballage")
        root = self.service("srv-fichiers-01/Espace racine")
        printer = self.service("srv-annecy-01/Imprimante étiquettes")
        robot = self.service("srv-annecy-01/Automate affinage")
        for when, command, thresholds, state, impact in (
                (SATURDAY, "check_icmp", "-a 5% 2% /", "WARNING", 2),
                (MONDAY, "-c check_emballage", "-a 15% 8% /", "CRITICAL", 5)):
            warp(*when)
            self.assertIn(command, self.launched(packing))
            self.assertIn(thresholds, self.launched(root))
            self.results(("srv-annecy-01/Imprimante étiquettes", 2, "refused"))
            self.assertEqual(printer.state, state)
            robot.update_business_impact_value()
            self.assertEqual(robot.business_impact, impact)

    def test_no_sms_for_the_robot_when_nobody_works(self):
        """Nor for the rule that it breaks. During the production, both are vital"""
        names = ("srv-annecy-01/Automate affinage", "srv-annecy-01/Affinage")
        failure = (names[0], 2, "refused")
        self.results(("srv-annecy-01", 0, "up"), ("srv-annecy-01/Température des caves", 0, "ok"))
        # Before the office, the hour of the SMS. Never back in time
        for when, impact, sms in (((2027, 1, 16, 12), 2, False), ((2027, 1, 18, 5), 5, True)):
            warp(*when)
            self.results(("srv-annecy-01", 0, "up"), (names[0], 0, "ok"))
            self.compute(names[1])
            self.lines("")
            self.results(failure, times=4)
            self.compute(names[1])
            self.sched.update_business_values()
            self.assertEqual([self.service(name).business_impact for name in names],
                             [impact, impact])
            self.results(failure)
            commands = {line.split(";")[4] for line in self.lines("SERVICE NOTIFICATION: astreinte;"
                                                                  "srv-annecy-01;Automate")}
            self.assertEqual("notifier-service-sms" in commands, sms, commands)
        # Still down when the production ends: not vital any more
        self.assertEqual(self.service(names[0]).state, "CRITICAL")
        warp(2027, 1, 23, 12)
        for _ in names:  # once a minute: the rule, then what broke it
            self.sched.update_business_values()
        self.assertEqual(self.service(names[0]).business_impact, 2)

    def test_triggers(self):
        users = self.service("srv-erp-01/Licences ERP")
        for count, state in ((79, "OK"), (90, "WARNING")):
            self.results(("srv-erp-01/Licences ERP", 0, "ok | users=%d" % count))
            self.results()
            self.assertEqual(users.state, state)
        self.assertEqual(users.output, "90 utilisateurs, licence de 100")
        self.results(*(("srv-web-0%d/HTTPS" % i, 0, "ok | time=%ds" % (2 * i)) for i in (1, 2, 3)))
        self.results(("srv-erp-01/Temps de réponse moyen", 0, "x"))
        self.results()
        mean = self.service("srv-erp-01/Temps de réponse moyen")
        self.assertEqual((mean.state, mean.output, mean.perf_data),
                         ("CRITICAL", "4.00 s en moyenne", "moyenne=4.00s;;3"))

    def test_passive_results(self):
        backup = self.service("srv-bdd-01/Sauvegarde nocturne")
        self.send("PROCESS_SERVICE_CHECK_RESULT", "srv-bdd-01", "Sauvegarde nocturne", "0",
                  "Sauvegarde OK|taille=42GB")
        self.assertEqual((backup.state, backup.output, backup.perf_data),
                         ("OK", "Sauvegarde OK", "taille=42GB"))
        time.sleep(25 * 3600)
        self.sched.check_freshness()
        self.assertEqual(backup.checks_in_progress, [])
        time.sleep(3600 + 60)
        self.sched.check_freshness()
        self.assertEqual([check.command.split("/")[-1] for check in backup.checks_in_progress],
                         ['check_dummy 2 "Aucune sauvegarde depuis 26 heures"'])

    def test_each_intrusion_is_notified(self):
        self.results(("rt-lyon-01", 0, "up"))
        for number in range(3):
            self.send("PROCESS_SERVICE_CHECK_RESULT", "rt-lyon-01", "Alerte du pare-feu", "2",
                      "Intrusion %d" % number)
            time.sleep(10)
        self.assertEqual([line[-11:] for line in self.lines(
            "SERVICE NOTIFICATION: exploitation;rt-lyon-01;Alerte du pare-feu")],
            ["Intrusion 0", "Intrusion 1", "Intrusion 2"])

    def test_the_text_of_the_raid_is_kept(self):
        for output in ("RAID OK", "RAID OK, disque 3 lent"):
            self.results(("srv-bdd-01/Contrôleur RAID", 0, output))
        self.assertIn("disque 3 lent", self.lines("Stalking.*RAID")[-1])

    def test_flapping(self):
        self.results(("rt-annecy-01", 0, "up"))
        for number in range(30):
            self.results(("rt-annecy-01/Liaison 4G de secours", 2 * (number % 2), "x"))
        self.assertTrue(self.service("rt-annecy-01/Liaison 4G de secours").is_flapping)
        self.assertTrue(self.lines("SERVICE FLAPPING ALERT: rt-annecy-01;.*STARTED"))

    def test_reactions(self):
        self.results(("srv-web-01", 0, "up"), ("srv-erp-01", 0, "up"), ("srv-bdd-01", 0, "up"),
                     ("srv-bdd-01/MySQL", 0, "ok"))
        self.lines("")
        failure = ("srv-web-01/HTTPS", 2, "refused")
        self.results(failure, times=3)
        lines = self.lines("SERVICE (EVENT HANDLER|NOTIFICATION): .*srv-web-01;HTTPS")
        self.assertEqual([line.split(";", 2)[2] for line in lines],
                         ["CRITICAL;SOFT;1;relancer-apache", "CRITICAL;SOFT;2;relancer-apache",
                          "CRITICAL;HARD;3;relancer-apache"])
        # Nobody is told in the first 10 minutes
        self.results(failure, times=9)
        self.assertEqual(self.notified("srv-web-01/HTTPS"), set())
        self.results(failure, times=3)
        self.assertEqual(self.notified("srv-web-01/HTTPS"), ADMINS)
        # The common reaction, for the services without their own
        self.results(("srv-erp-01/File des impressions", 2, "ko"))
        self.assertIn("SERVICE EVENT HANDLER: srv-erp-01;File des impressions;CRITICAL;SOFT;1;"
                      "journaliser-evenement", self.lines("EVENT HANDLER"))
        self.results(("srv-erp-01/Mémoire", 2, "plein"), times=4)
        self.assertTrue(self.lines("SERVICE SNAPSHOT: srv-erp-01;Mémoire;CRITICAL"))
        memory = self.service("srv-erp-01/Mémoire")
        self.assertTrue(self.command(memory, memory.snapshot_command)
                        .endswith('-C "photo_processus"'))

    def test_commands_for_each_result(self):
        self.results(("srv-bdd-01/MySQL", 1, "lent;ici|temps=2s"), sleep=False)
        commands = [action.command.split("/")[-1] for action in self.sched.actions.values()]
        metrics = [line for line in commands if line.startswith("envoyer_metriques.py")]
        self.assertTrue(metrics[0].endswith('"srv-bdd-01" "MySQL" "temps=2s"'), metrics)
        self.results(("srv-fichiers-01/Espace racine", 0,
                      "ok|used=91%;80;90 'C: used'=5;1;2"), sleep=False)
        self.assertTrue([action.command for action in self.sched.actions.values() if
                         action.command.endswith('"used=91%;80;90 C: used=5;1;2"')])
        self.assertIn('commande_externe.py --serveur 192.0.2.250:50000 '
                      'PROCESS_SERVICE_CHECK_RESULT "srv-bdd-01" "MySQL" 1 "lentici"', commands)

    def test_maintenance(self):
        erp = self.service("srv-erp-01/Application ERP")
        for hour, in_downtime in ((1, False), (3, True)):  # the second sunday of the month
            warp(2027, 1, 10, hour)
            self.sched.update_downtimes_and_comments()
            self.sched.update_downtimes_and_comments()
            self.assertEqual(erp.in_scheduled_downtime, in_downtime)
        deploy = self.host("srv-deploi-01")
        self.assertIn("-c check_deploiement", self.command(deploy, deploy.maintenance_check_command))
        self.results()
        for code, in_downtime in ((0, False), (2, True)):
            self.scheduler_loop(1, [{"item": deploy, "exit_status": code, "output": "x",
                                     "check_variant": "maintenance"}], verbose=False)
            self.sched.update_downtimes_and_comments()
            self.assertEqual(deploy.in_scheduled_downtime, in_downtime)

    def test_commands_of_an_operator(self):
        """The two of README.md, as they are written there"""
        lines = re.findall(r"(?m)^commande_externe\.py (.*)$", README)
        downtime, acknowledge = (shlex.split(line) for line in lines)
        self.results(("srv-erp-01", 0, "up"))
        self.send(*downtime)
        self.assertEqual({name for name in ("srv-web-01", "srv-web-02", "srv-web-03", "srv-bdd-01")
                          if self.service(name + "/HTTPS" if "web" in name else name + "/MySQL")
                          .in_scheduled_downtime}, {"srv-web-01", "srv-web-02", "srv-web-03"})
        memory = self.service("srv-erp-01/Mémoire")
        self.results(("srv-erp-01/Mémoire", 2, "plein"), times=4)
        self.send(*acknowledge)
        self.assertTrue(memory.problem_has_been_acknowledged)
        time.sleep(4 * 3600 + 60)
        self.sched.check_for_expire_acknowledge()
        self.assertFalse(memory.problem_has_been_acknowledged)


class TestBusinessRules(ExampleTest):

    def test_members(self):
        for name, members in {
                "metier/Horloges des frontaux": {"srv-web-0%d/Horloge" % i for i in (1, 2, 3)},
                "metier/Disques de production": {
                    "srv-bdd-01/Disque systeme", "srv-bdd-01/Disque donnees",
                    "srv-erp-01/Disque systeme", "srv-erp-01/Disque erp"},
                "srv-web-02/Frontal complet": {"srv-web-02/HTTPS", "srv-web-02/Charge",
                                               "srv-web-02/Horloge"},
                "srv-annecy-01/Machines usine": {"rt-annecy-01", "sw-annecy-01", "srv-annecy-01"},
                "srv-annecy-01/Affinage": {"srv-annecy-01/Température des caves",
                                           "srv-annecy-01/Automate affinage"},
        }.items():
            rule = self.service(name).business_rule
            self.assertEqual(set(self.names(rule.list_all_elements())), members)

    def test_states(self):
        rules = ["metier/" + name for name in (
            "Boutique en ligne", "Au moins deux frontaux", "Un frontal en panne au plus",
            "Moitié des frontaux", "Capacité de la boutique")]
        fronts = ["srv-web-0%d/HTTPS" % i for i in (1, 2, 3)]
        self.results(*((name, 0, "ok") for name in [*fronts, "srv-bdd-01/MySQL"]))
        ok, warning, critical = "OK", "WARNING", "CRITICAL"
        for down, states in enumerate(((ok, ok, ok, ok, ok),
                                       (ok, ok, ok, ok, warning),
                                       (ok, critical, critical, critical, warning),
                                       (critical, critical, critical, critical, critical))):
            if down:
                self.results((fronts[down - 1], 2, "ko"), times=3)
            self.compute(*rules)
            self.assertEqual(tuple(self.service(name).state for name in rules), states)
        status, *members = re.split(r" ?\[|\]\[|\]", self.service(rules[0]).output)
        self.assertEqual((status, set(members)),
                         ("CRITICAL", {""} | {"CRITICAL: " + name for name in fronts}))
        self.results(*((name, 0, "ok") for name in fronts))
        self.results(("srv-bdd-01/MySQL", 2, "ko"), times=3)
        self.compute(rules[0])
        self.assertEqual(self.service(rules[0]).state, "CRITICAL")

    def test_not(self):
        warp(*SATURDAY)
        for code, state in ((0, "CRITICAL"), (2, "OK")):
            self.results(("sw-recette-01", 0, "up"), ("srv-recette-01", code, "x"), times=3)
            self.compute("sw-recette-01/Recette éteinte la nuit")
            rule = self.service("sw-recette-01/Recette éteinte la nuit")
            self.assertEqual((rule.state, rule.output),
                             (state, state + " : la recette doit être éteinte"))

    def test_smart_notifications(self):
        rules = ("metier/Prise de commande", "metier/Boutique en ligne")
        self.results(*((name, 0, "up") for name in ("metier", "srv-erp-01", "srv-bdd-01")))
        self.results(("srv-erp-01/Application ERP", 0, "ok"), ("srv-bdd-01/MySQL", 2, "ko"), times=3)
        self.sched.run_external_command(
            "[%d] SCHEDULE_SVC_DOWNTIME;srv-bdd-01;MySQL;%d;%d;1;0;0;exploitation;migration"
            % (time.time(), time.time() - 1, time.time() + 7200))
        self.results(sleep=False)
        self.compute(*rules)
        self.assertEqual({self.service(name).state for name in rules}, {"CRITICAL"})
        lines = self.lines("SERVICE NOTIFICATION: ")
        self.assertFalse([line for line in lines if "Prise de commande" in line])
        self.assertTrue([line for line in lines if "Boutique en ligne" in line])

    def test_cluster(self):
        """UP with one front, and the fronts do not notify any more"""
        self.assertEqual({tuple(self.host("srv-web-0%d" % i).notification_options)
                          for i in (1, 2, 3)}, {("n",)})
        for down, state in ((("srv-web-01", "srv-web-02"), "UP"), (("srv-web-03",), "DOWN")):
            self.results(*((name, 2, "ko") for name in down), times=3)
            self.compute("grappe-boutique")
            self.assertEqual(self.host("grappe-boutique").state, state)


class TestAlerts(ExampleTest):

    def test_one_failure_of_the_network(self):
        names = ("rt-lyon-01", "sw-lyon-01", "srv-bdd-01")
        self.results(*((name, 0, "up") for name in names))
        self.results(("rt-lyon-01", 2, "ko"), times=2)
        self.assertEqual([self.host(name).state for name in names],
                         ["DOWN", "UNREACHABLE", "UNREACHABLE"])
        self.assertEqual({line.split(";")[1] for line in self.lines("HOST NOTIFICATION")},
                         {"rt-lyon-01"})

    def test_dependencies(self):
        def causes(item):
            return {dep[0].get_full_name() for dep in [*item.act_depend_of, *item.chk_depend_of]}

        self.assertIn("srv-bdd-01", causes(self.host("srv-erp-01")))
        self.assertIn("srv-bdd-01/MySQL", causes(self.service("srv-erp-01/Application ERP")))
        self.assertIn("srv-bdd-01/MySQL", causes(self.service("srv-web-02/HTTPS")))
        # explode_hostgroup: the one of the same host only
        self.assertEqual({name for name in causes(self.service("srv-web-02/Cache des pages"))
                          if "/" in name}, {"srv-web-02/HTTPS"})
        # Without its database, the ERP does not notify
        self.results(("srv-bdd-01", 0, "up"), ("srv-erp-01", 0, "up"))
        self.results(("srv-bdd-01", 2, "ko"), times=2)
        self.results(("srv-erp-01", 2, "ko"), times=2)
        self.assertEqual({line.split(";")[1] for line in self.lines("HOST NOTIFICATION")},
                         {"srv-bdd-01"})

    def test_escalation_by_time(self):
        self.results(("srv-bdd-01", 0, "up"))
        self.results(("srv-bdd-01/MySQL", 2, "ko"), times=50)
        self.assertEqual(self.notified("srv-bdd-01/MySQL"), ADMINS)
        self.results(("srv-bdd-01/MySQL", 2, "ko"), times=20)
        self.assertEqual(self.notified("srv-bdd-01/MySQL"),
                         TEAMS)

    def test_escalation_by_number(self):
        """The on-call team from the second alert to the fourth, one hour after the first one"""
        self.results(("srv-erp-01", 0, "up"), ("srv-bdd-01", 0, "up"))
        failure = ("srv-erp-01/Application ERP", 2, "ko")
        told = []
        for _ in range(6):
            self.results(failure, times=30)
            told.append(self.notified("srv-erp-01/Application ERP"))
        self.assertEqual(told, [ADMINS, set(), TEAMS, TEAMS, TEAMS, ADMINS])

    def test_escalation_of_hosts(self):
        self.results(("srv-bdd-01", 0, "up"))
        self.results(("srv-bdd-01", 2, "ko"), times=110)
        self.assertEqual(self.notified("srv-bdd-01"), ADMINS)
        self.results(("srv-bdd-01", 2, "ko"), times=20)
        self.assertEqual(self.notified("srv-bdd-01"), TEAMS | {"atelier"})

    def test_who_is_told_and_how(self):
        def ways(contact, when, impact):
            warp(*when)
            return {way.notificationway_name
                    for way in self.sched.contacts.find_by_name(contact).notificationways
                    if way.want_service_notification(time.time(), "CRITICAL", "PROBLEM", impact)}

        self.assertEqual(ways("astreinte", SATURDAY, 5), {"email", "sms-nuit"})
        self.assertEqual(ways("astreinte", SATURDAY, 3), {"email"})
        self.assertEqual(ways("astreinte", MONDAY, 5), {"email"})
        self.assertEqual(ways("tickets", MONDAY, 2), set())
        self.assertEqual(len(ways("tickets", MONDAY, 3)), 1)
        # The direction sees the services, and gets nothing
        warp(*MONDAY)
        self.results(("srv-bdd-01", 0, "up"))
        self.results(("srv-bdd-01/MySQL", 2, "ko"), times=4)
        self.assertIn("direction", {contact.contact_name
                                    for contact in self.service("srv-bdd-01/MySQL").contacts})
        self.assertEqual(self.notified("srv-bdd-01/MySQL"), ADMINS)
