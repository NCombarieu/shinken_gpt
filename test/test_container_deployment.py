"""compose.yaml and the container laboratory: options that no unit test runs for real."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("arbiter", "scheduler", "poller", "reactionner", "broker", "receiver")


def compose_blocks():
    """First-level blocks of compose.yaml, and the ones of each service."""
    text = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^\s*#.*\n", "", text)
    blocks = dict(re.findall(r"(?ms)^([\w-]+):(.*?)(?=^\S|\Z)", text))
    services = dict(re.findall(r"(?ms)^  ([\w-]+):\n(.*?)(?=^  \S|\Z)", blocks["services"]))
    return blocks, services


def test_compose_services_are_read_only_and_limited():
    blocks, services = compose_blocks()
    common = blocks["x-shinken"]
    assert common.startswith(" &shinken\n")
    for option in ("read_only: true", "tmpfs:\n    - /tmp:mode=1777\n    - /run/shinken:mode=1777",
                   "mem_limit: ${SHINKEN_MEM_LIMIT:-4g}",
                   "pids_limit: ${SHINKEN_PIDS_LIMIT:-1024}", "stop_grace_period: 60s"):
        assert "\n  %s\n" % option in common
    for role in ROLES:
        assert "<<: *shinken\n" in services[role]
        assert "read_only" not in services[role]
        assert ("pids_limit: *workers-pids-limit" in services[role]) == (
            role in ("poller", "reactionner"))


def test_compose_limits_the_output_of_the_containers():
    # Written to a file without limit, it fills the disk of the host
    common = compose_blocks()[0]["x-shinken"]
    logging = re.search(r"(?m)^  logging:\n((?:    .*\n)+)", common).group(1)
    assert re.search(r"(?m)^      max-size: \S+", logging)


def test_selinux_lets_the_containers_share_their_files():
    # As in the quadlets: see test_quadlets.py
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    common = compose.partition("\nx-")[2].partition("\nservices:\n")[0]
    assert "\n    - label=level:s0\n" in common.partition("  security_opt:")[2]


def test_apparmor_lets_the_containers_stop():
    # As in the quadlets: see test_quadlets.py
    common = compose_blocks()[0]["x-shinken"]
    security = re.search(r"(?m)^  security_opt:\n((?:    .*\n)+)", common).group(1)
    assert {"    - no-new-privileges:true", "    - apparmor=unconfined"} <= set(
        security.splitlines())


def test_ping_is_allowed_to_the_group_of_the_image_only():
    # Without root a user has 65536 group numbers: the kernel refuses a wider range
    # (EINVAL), and the poller never starts
    group = re.search(r"groupadd --gid (\d+) shinken",
                      (ROOT / "Containerfile").read_text(encoding="utf-8")).group(1)
    quadlet = ROOT / "deploy" / "quadlet" / "shinken-poller.container"
    for path in (ROOT / "compose.yaml", quadlet):
        assert re.findall(r'(?m)^[^#]*ping_group_range[=:]\W*(\d+ \d+)"$',
                          path.read_text(encoding="utf-8")) == ["%s %s" % (group, group)]


def test_no_outgoing_connection_takes_the_port_of_livestatus():
    # 50000 is in the range that Linux gives to these connections. As in the quadlets
    broker = compose_blocks()[1]["broker"]
    sysctls = re.search(r"(?m)^    sysctls:\n((?:      .*\n)+)", broker)
    assert sysctls and sysctls.group(1) == (
        '      net.ipv4.ip_local_reserved_ports: "50000"\n')


def test_env_example_gives_the_defaults_of_compose():
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    example = dict(re.findall(r"(?m)^(\w+)=(.*)$",
                              (ROOT / ".env.example").read_text(encoding="utf-8")))
    defaults = dict(re.findall(r"\$\{(\w+):-([^}]*)\}", compose))
    assert {name: example.get(name) for name in defaults} == defaults


def test_podman_restart_service_starts_the_containers_of_compose():
    # podman-restart.service runs "podman start --all --filter restart-policy=always":
    # with "unless-stopped" nothing starts after a reboot, without any message
    page = (ROOT / "doc" / "exploitation" / "04-demarrage-au-boot.md").read_text(encoding="utf-8")
    assert "podman-restart.service" in page
    policy = re.findall(r"podman ps -a --filter restart-policy=(\S+)", page)
    assert policy == ["always"]
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert set(re.findall(r"(?m)^ +restart: *(.*)$", compose)) == set(policy)


def test_the_page_of_the_configuration_has_every_variable():
    page = (ROOT / "doc" / "exploitation" / "02-configuration.md").read_text(encoding="utf-8")
    deployment, container = page.split("## Ce que fait le conteneur au démarrage")

    def documented(text):
        rows = re.findall(r"(?m)^\| (`[A-Z].*?`) \|", text)
        return {name for row in rows for name in re.findall(r"`([A-Z_]+)\*?`", row)}

    env = set(re.findall(r"(?m)^([A-Z_]+)=",
                         (ROOT / ".env.example").read_text(encoding="utf-8")))
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert set(re.findall(r"\$\{([A-Z_]+)", compose)) == env
    # The ones of the experimental services share two rows
    assert {re.sub(r"^(GRAFANA_|INFLUXDB_).*", r"\1", name) for name in env} == \
        documented(deployment)

    entrypoint = (ROOT / "containers" / "entrypoint.sh").read_text(encoding="utf-8")
    read = set(re.findall(r"\$\{(SHINKEN_[A-Z_]+):[-=]", entrypoint))
    assert "SHINKEN_CONFIG" in read
    given = set(re.findall(r"(?m)^    (SHINKEN_[A-Z_]+|TZ):", compose))
    assert read | given <= documented(container.split("\n## ")[0])


def test_shared_mounts_have_a_shared_selinux_label():
    # Z gives the directory to one container: on an enforcing host the others lose it
    lab = (ROOT / "integration" / "podman-lab.sh").read_text(encoding="utf-8")
    common = re.search(r"^common_args=\(\n(.*?)^\)", lab, re.S | re.M).group(1)
    files = {"podman-lab.sh": common,
             "compose.yaml": (ROOT / "compose.yaml").read_text(encoding="utf-8")}
    for path in (ROOT / "deploy" / "quadlet").glob("*.container"):
        files[path.name] = path.read_text(encoding="utf-8")
    shared = re.compile(r":(/etc/shinken|/var/lib/shinken|/var/log/shinken|/opt/shinken-integration"
                        r"|/usr/local/lib/shinken/plugins-local):(\S*?)\"?$", re.M)
    for name, text in files.items():
        mounts = shared.findall(text)
        assert mounts, name
        assert [mount for mount in mounts if "z" not in mount[1].split(",")] == [], name
