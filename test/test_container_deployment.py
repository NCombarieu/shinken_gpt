"""compose.yaml and the container laboratory: options that no unit test runs for real."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
