#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""The man pages describe the options that the commands really have."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGES = sorted(path.stem for path in (ROOT / "manpages" / "sources").glob("*.rst"))
OPTION = re.compile(r"(?<![\w-])--?[A-Za-z][\w-]*")


def get_help(*args):
    result = subprocess.run([sys.executable, str(ROOT / "bin" / args[0]), *args[1:]],
                            capture_output=True, text=True, timeout=50, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout


def get_source(name):
    return (ROOT / "manpages" / "sources" / (name + ".rst")).read_text(encoding="utf-8")


def get_page(name):
    page = (ROOT / "manpages" / "manpages" / (name + ".8")).read_text(encoding="utf-8")
    return page.replace("\\-", "-").replace("\\fP", "").replace("\\fB", "").replace("\n.B ", "\n")


def get_options(text):
    """The options of the lines that begin with one, but not the ones of their description."""
    options = set()
    for line in re.findall(r"^\s+(-.*)$", text, re.M):
        options.update(OPTION.findall(re.split(r"\s{2,}", line)[0]))
    return options


@pytest.mark.parametrize("name", PAGES)
def test_options(name):
    source = get_source(name)
    options = get_options(source[source.index("OPTIONS\n====="):])
    assert "--help" in options
    assert options == get_options(get_help(name, "--help"))
    # The generated page is up to date
    page = get_page(name)
    assert [option for option in options if option not in page] == []
    date = re.search(r"^:Date: +(\S+)$", source, re.M).group(1)
    assert '"%s"' % date in page
    assert "/home/" not in page


def test_shinken_commands():
    help_text = get_help("shinken", "--list")
    commands = re.findall(r"^\t(\S+) :(.*)$", help_text, re.M)
    assert len(commands) > 5
    for text in (get_source("shinken"), get_page("shinken")):
        for command, description in commands:
            if "Removed" in description:
                assert command in text
                continue
            # Its options are in the first line of its paragraph
            line, = [line for line in text.splitlines()
                     if re.match(re.escape(command) + r"( |$)", line)]
            options = set(OPTION.findall(get_help("shinken", "-h", command)))
            assert set(OPTION.findall(line)) == options - {"--cls"}


def test_broker_modules():
    text = get_source("shinken-broker")
    for name in re.findall(r"\*\*([\w-]+)\*\*", text):
        if name != "shinken-broker":
            assert (ROOT / "modules" / name.replace("-", "_") / "module.py").is_file(), name
