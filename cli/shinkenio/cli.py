#!/usr/bin/env python3

# Copyright (C) 2009-2014:
#    Gabes Jean, naparuba@gmail.com
#    Gerhard Lausser, Gerhard.Lausser@consol.de
#    Gregory Starck, g.starck@gmail.com
#    Hartmut Goebel, h.goebel@goebel-consult.de
#
# This file is part of Shinken.
#
# Shinken is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""Install packages from this machine: the shinken.io site does not exist any more.

A package is a directory, or a tar or zip archive, with a package.json file (its name, at
least) and one or several of these directories:

* module/   the code of a module, installed in <modules_dir>/<name>
* etc/      configuration files, merged in the configuration directory
* pack/     a configuration pack, installed in <packs>/<name>
* libexec/  plugins
* share/    files for the web interfaces
"""

import json
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
import zlib

from shinken.log import logger


# Will be populated by the shinken CLI command.
CONFIG = None

DEFAULT_MODULES_DIR = "/var/lib/shinken/modules"
IGNORED_FILES = re.compile(r"\.git|__pycache__$|.*~$")


def fail(message, *args):
    logger.error(message, *args)
    sys.exit(2)


def get_modules_dir():
    """The directory where the daemons look for the modules."""
    config_path = os.path.join(CONFIG["paths"]["etc"], "shinken.cfg")
    try:
        with open(config_path, encoding="utf-8", errors="replace") as config_file:
            values = re.findall(r"^\s*modules_?dir\s*=([^;\n]*)", config_file.read(), re.M)
    except FileNotFoundError:
        return CONFIG["paths"]["modules"]
    modules_dir = values[-1].strip() if values else DEFAULT_MODULES_DIR
    return os.path.join(CONFIG["paths"]["etc"], modules_dir)


def extract(archive, directory):
    """Extract a tar or zip archive that maybe comes from somebody else."""
    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zip_file:
                for info in zip_file.infolist():
                    if ".." in info.filename.split("/") or info.filename.startswith("/"):
                        fail("Unsafe path in the archive: %s", info.filename)
                    if stat.S_ISLNK(info.external_attr >> 16):
                        fail("Links are not supported in an archive: %s", info.filename)
                zip_file.extractall(directory)
            return
        if not hasattr(tarfile, "data_filter"):
            fail("Python 3.11.4 or later is needed to extract a tar archive safely, "
                 "please extract it and install the directory")
        with tarfile.open(archive, "r:*") as tar_file:
            for member in tar_file:
                if member.issym() or member.islnk():
                    fail("Links are not supported in an archive: %s", member.name)
            tar_file.extractall(directory, filter="data")
    except (tarfile.TarError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exp:
        fail("Cannot extract the archive %s: %s", archive, exp)


def get_package_directory(source, tmpdir):
    """Return the directory of the package.json file of a directory or of an archive."""
    if os.path.isdir(source):
        directory = source
    elif os.path.isfile(source):
        extract(source, tmpdir)
        directory = tmpdir
        entries = os.listdir(tmpdir)
        # All the files are often in one directory: name-1.0/
        if len(entries) == 1 and "package.json" not in entries:
            directory = os.path.join(tmpdir, entries[0])
    else:
        fail("No such directory or archive: %s", source)
    if not os.path.isfile(os.path.join(directory, "package.json")):
        fail("There is no package.json file in %s: this is not a shinken package", source)
    return directory


def read_package_name(directory):
    try:
        with open(os.path.join(directory, "package.json"), encoding="utf-8") as package_file:
            name = json.load(package_file)["name"]
    except (ValueError, KeyError, TypeError) as exp:
        fail("Bad package.json file, it must be an object with a name: %r", exp)
    # It is the name of the directories
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
        fail("Bad name in the package.json file: %r", name)
    return name


def copy_tree(source, destination, installed, keep_existing=False, executable=False):
    """Copy the files in destination, and add their paths to the installed list.

    They must be readable by the daemons, whatever the rights in the package are.
    """
    for directory, subdirs, files in os.walk(source):
        subdirs[:] = [name for name in subdirs if not IGNORED_FILES.match(name)]
        for name in subdirs:
            if os.path.islink(os.path.join(directory, name)):
                fail("Links to a directory are not supported: %s", os.path.join(directory, name))
        target_dir = os.path.normpath(
            os.path.join(destination, os.path.relpath(directory, source)))
        if not os.path.isdir(target_dir):
            os.makedirs(target_dir)
            os.chmod(target_dir, 0o755)
        for name in files:
            if IGNORED_FILES.match(name):
                continue
            path, target = os.path.join(directory, name), os.path.join(target_dir, name)
            if keep_existing and os.path.exists(target):
                print("Kept: %s already exists (use --force to replace it)" % target)
                continue
            shutil.copyfile(path, target)
            os.chmod(target, 0o755 if executable or os.access(path, os.X_OK) else 0o644)
            installed.append(target)


def install_module(source, destination, installed):
    """Install the code of a module, or replace all the code of the previous version."""
    modules_dir, name = os.path.split(destination)
    os.makedirs(modules_dir, exist_ok=True)
    # The daemons ignore the names that begin with a dot
    tmpdir = tempfile.mkdtemp(prefix=".%s." % name, dir=modules_dir)
    try:
        files = []
        copy_tree(source, os.path.join(tmpdir, "new"), files)
        if os.path.exists(destination):
            os.rename(destination, os.path.join(tmpdir, "old"))
        os.rename(os.path.join(tmpdir, "new"), destination)
        installed.extend(path.replace(os.path.join(tmpdir, "new"), destination, 1)
                         for path in files)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def install_package(source, update=False, force=False, modules_dir=None, etc_dir=None):
    paths = CONFIG["paths"]
    with tempfile.TemporaryDirectory(prefix="shinken-") as tmpdir:
        package = get_package_directory(source, tmpdir)
        name = read_package_name(package)
        parts = [part for part in ("module", "etc", "pack", "libexec", "share")
                 if os.path.isdir(os.path.join(package, part))]
        if not parts:
            fail("There is nothing to install in %s: no module, etc, pack, libexec nor share "
                 "directory", source)
        # This directory is also the name of a python package
        module_dir = os.path.join(modules_dir or get_modules_dir(), re.sub(r"\W", "_", name))
        if "module" in parts and os.path.exists(module_dir) and not update and not force:
            fail("The module %s is already installed in %s. Use update to replace its code, or "
                 "--force to also replace its configuration", name, module_dir)

        installed = []
        if "module" in parts:
            install_module(os.path.join(package, "module"), module_dir, installed)
        # An update does not touch the configuration
        if "etc" in parts and not update:
            copy_tree(os.path.join(package, "etc"), etc_dir or paths["etc"], installed,
                      keep_existing=not force)
        if "pack" in parts and not update:
            copy_tree(os.path.join(package, "pack"), os.path.join(paths["packs"], name),
                      installed, keep_existing=not force)
        if "libexec" in parts:
            copy_tree(os.path.join(package, "libexec"), paths["libexec"], installed,
                      executable=True)
        if "share" in parts:
            copy_tree(os.path.join(package, "share"), paths["share"], installed)

        inventory = os.path.join(paths["inventory"], name)
        os.makedirs(inventory, exist_ok=True)
        shutil.copyfile(os.path.join(package, "package.json"),
                        os.path.join(inventory, "package.json"))
        with open(os.path.join(inventory, "content.json"), "w", encoding="utf-8") as content_file:
            json.dump([{"name": path, "type": "0"} for path in installed], content_file)

    for path in installed:
        print("Installed: %s" % path)
    print("OK %s. Restart the daemons that use it." % name)


def do_install(source=None, local=False, force=False, modules_dir=None, etc_dir=None):
    if not local or not source:
        fail("shinken.io does not exist any more: use shinken install --local "
             "<directory or archive>")
    install_package(source, force=force, modules_dir=modules_dir, etc_dir=etc_dir)


def do_update(source=None, local=False, modules_dir=None):
    if not local or not source:
        fail("shinken.io does not exist any more: use shinken update --local "
             "<directory or archive>")
    install_package(source, update=True, modules_dir=modules_dir)


def do_publish(*_):
    fail("shinken.io does not exist any more: nothing can be published")


def do_search(*_):
    fail("shinken.io does not exist any more: nothing can be searched")


def do_inventory(*names):
    inventory = CONFIG["paths"]["inventory"]
    packages = sorted(os.listdir(inventory)) if os.path.isdir(inventory) else []
    for name in names:
        if name not in packages:
            fail("The package %s is not installed", name)
    for name in packages:
        if names and name not in names:
            continue
        content_p = os.path.join(inventory, name, "content.json")
        print(name)
        try:
            with open(content_p, encoding="utf-8") as content_file:
                for entry in json.load(content_file):
                    print(("(d)" if str(entry["type"]) == "5" else "(f)") + entry["name"])
        except (OSError, ValueError, KeyError, TypeError) as exp:
            logger.error('Bad %s file "%s"', content_p, exp)


LOCAL_ARG = {
    "name": "--local",
    "description": "Install a directory or an archive (tar or zip). It is mandatory",
    "type": "bool",
}
MODULES_DIR_ARG = {
    "name": "--modules-dir",
    "description": "Where the modules are. Default: modules_dir of shinken.cfg",
}

exports = {
    do_install: {
        "keywords": ["install"],
        "args": [
            {"name": "source", "description": "Directory or archive of the package"},
            LOCAL_ARG,
            {
                "name": "--force",
                "description": "Replace the module and the configuration files that already exist",
                "type": "bool",
            },
            MODULES_DIR_ARG,
            {
                "name": "--etc-dir",
                "description": "Where the configuration is. Default: etc in shinken.ini, "
                               "or /etc/shinken",
            },
        ],
        "description": "Install a package from this machine",
    },
    do_update: {
        "keywords": ["update"],
        "args": [
            {"name": "source", "description": "Directory or archive of the package"},
            LOCAL_ARG,
            MODULES_DIR_ARG,
        ],
        "description": "Update a package from this machine, without its configuration",
    },
    do_inventory: {
        "keywords": ["inventory"],
        "args": [],
        "description": "List locally installed packages",
    },
    do_publish: {
        "keywords": ["publish"],
        "args": [],
        "description": "Removed: shinken.io does not exist any more",
    },
    do_search: {
        "keywords": ["search"],
        "args": [],
        "description": "Removed: shinken.io does not exist any more",
    },
}
