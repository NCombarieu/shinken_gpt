"""The lock files of the container image, and requirements.txt, follow pyproject.toml."""

import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


def read_lock(name):
    """The locked entries of a file: {package: (version, number of hashes)}."""
    text = (ROOT / name).read_text(encoding="utf-8").replace("\\\n", " ")
    entries = {}
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            requirement = Requirement(line.partition("--hash")[0])
            entries[canonicalize_name(requirement.name)] = (
                str(requirement.specifier), len(re.findall(r"--hash=sha256:[0-9a-f]{64}\b", line)))
    return entries


def expected(name):
    if name == "requirements-build.lock":
        lines = (ROOT / "requirements-build.in").read_text(encoding="utf-8").splitlines()
        return [line for line in lines if not line.startswith("#")]
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    # The image installs shinken[livestatus]
    return project["dependencies"] + project["optional-dependencies"]["livestatus"]


@pytest.mark.parametrize("name", ["requirements.lock", "requirements-build.lock"])
def test_lock_satisfies_the_requirements(name):
    # After a change of the dependencies: containers/lock-requirements.sh
    lock = read_lock(name)
    for line in expected(name):
        requirement = Requirement(line)
        version, _ = lock[canonicalize_name(requirement.name)]
        assert requirement.specifier.contains(version.removeprefix("=="), prereleases=True), line
    for package, (version, hashes) in lock.items():
        assert version.startswith("=="), package
        assert hashes, package


def test_requirements_txt_asks_for_the_same():
    # For the administrators who install with "pip install -r requirements.txt"
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert sorted(line for line in lines if line and not line.startswith("#")) == sorted(
        project["dependencies"])


def test_build_system_uses_the_locked_tools():
    # The build runs without isolation: only what is locked is installed
    system = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["build-system"]
    lock = read_lock("requirements-build.lock")
    for line in system["requires"]:
        requirement = Requirement(line)
        assert requirement.specifier.contains(lock[requirement.name][0].removeprefix("=="))


def test_image_installs_only_what_is_locked():
    text = (ROOT / "Containerfile").read_text(encoding="utf-8").replace("\\\n", " ")
    assert re.search(r"(?m)^ARG PYTHON_IMAGE=\S+@sha256:[0-9a-f]{64}$", text)
    downloads = re.findall(r"-m pip (?:install|wheel)(?:(?!&&).)*", text)
    assert len(downloads) == 3
    for command in downloads:
        assert "--require-hashes" in command or "--no-index" in command, command
