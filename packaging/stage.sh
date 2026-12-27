#!/bin/bash
# Install Shinken in a build root: the common part of the deb and rpm packages.
#
# Usage: packaging/stage.sh --root DIR [--python BIN] [--version VERSION]
#                           [--plugins-dir DIR] [--unit-dir DIR] [--without-python]
#                           [--without-check-icmp]
#
#   --root DIR          where to install, as if it were /
#   --python BIN        Python of the distribution, 3.11 or more (default: python3).
#                       The packages must depend on this very version: 3.13 does
#                       not read the libraries installed for 3.12
#   --version VERSION   version of the package: refused if the code has another one
#   --plugins-dir DIR   monitoring plugins of the distribution: $NAGIOSPLUGINSDIR$
#                       (default: /usr/lib/nagios/plugins)
#   --unit-dir DIR      units of systemd (default: /usr/lib/systemd/system)
#   --without-python    leave the virtual environment out (the tests have no network)
#   --without-check-icmp  the pings use check_ping: the plugins of the distribution let
#                       only root and the group nagios run check_icmp (EPEL)
#
# What goes where:
#   /usr/lib/shinken/venv             Shinken and its Python dependencies, in a virtual
#                                     environment on the Python of the distribution
#   /usr/lib/shinken/{modules,libexec,cli}
#   /usr/bin/shinken*                 commands, run by the Python of this environment
#   /etc/shinken                      etc/ of the sources, adapted to these paths
#   /usr/lib/{systemd,sysusers.d,tmpfiles.d}, /usr/share/man, /var
# The content of each package is in debian/*.install, for the rpm too.
#
# The dependencies come from requirements.lock and requirements-build.lock, with
# their hashes. pip downloads them, or takes them in a directory:
#   PIP_NO_INDEX=1 PIP_FIND_LINKS=/path/to/wheels
# Does not need root.
set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
LIB=/usr/lib/shinken

fail() {
    echo "stage.sh: $*" >&2
    exit 1
}

root='' python=python3 version='' with_python=1 with_check_icmp=1
plugins_dir=/usr/lib/nagios/plugins
unit_dir=/usr/lib/systemd/system
while (( $# )); do
    case "$1" in
        --root) root=$2; shift 2 ;;
        --python) python=$2; shift 2 ;;
        --version) version=$2; shift 2 ;;
        --plugins-dir) plugins_dir=$2; shift 2 ;;
        --unit-dir) unit_dir=$2; shift 2 ;;
        --without-python) with_python=0; shift ;;
        --without-check-icmp) with_check_icmp=0; shift ;;
        *) fail "unknown option $1" ;;
    esac
done
[[ -n $root ]] || fail "--root is missing"
mkdir -p "$root"
root=$(cd "$root" && pwd)
[[ $root != / ]] || fail "--root / would change this machine"

code_version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$SRC/pyproject.toml")
if [[ -n $version && $version != "$code_version" ]]; then
    fail "the package has the version $version, pyproject.toml $code_version"
fi

# The files of the packages do not depend on the umask of the one who builds
umask 022
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

copy() {
    # copy SOURCE TARGET: a directory, without the examples for the developers nor
    # what a working tree may contain
    mkdir -p "$root$2"
    tar -C "$SRC/$1" --exclude=__pycache__ --exclude='*.pyc' --exclude=.gitignore \
        --exclude='./dummy_*' --exclude='shared_secret' --exclude='*.key' --exclude='*.pem' \
        -cf - . | tar -C "$root$2" --no-same-owner -xf -
}

# --- Python environment ------------------------------------------------------
venv=$root$LIB/venv
if (( with_python )); then
    # The interpreter by its full name (python3.13): after an update of the
    # distribution, "python3" is another version and does not see these libraries
    python=$("$python" -c 'import os, sys
name = "python%d.%d" % sys.version_info[:2]
assert sys.version_info >= (3, 11), name + " is too old, 3.11 is the minimum"
print(os.path.join(os.path.dirname(sys.executable), name))')

    # Tools of the build, which stay out of the packages. "pip --python" installs in
    # an environment that has no pip: the daemons do not need it.
    "$python" -m venv "$work/build"
    pip() {
        "$work/build/bin/python" -m pip --quiet --disable-pip-version-check --no-cache-dir "$@"
    }
    pip install --require-hashes --only-binary :all: -r "$SRC/requirements-build.lock"
    # On a copy: the build writes in the sources
    mkdir "$work/src"
    cp -R "$SRC"/{pyproject.toml,setup.py,setup.cfg,README.rst,COPYING,shinken,bin} \
        "$work/src/"
    find "$work/src" -name __pycache__ -prune -exec rm -rf {} +
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-315532800} "$work/build/bin/python" -m build \
        --wheel --no-isolation --outdir "$work/dist" "$work/src" >/dev/null

    "$python" -m venv --without-pip "$venv"
    # No compilation: the libraries that it would link are not in the dependencies
    pip --python "$venv/bin/python" install --require-hashes --only-binary :all: --no-compile \
        -r "$SRC/requirements.lock"
    pip --python "$venv/bin/python" install --no-index --find-links "$work/dist" --no-deps \
        --no-compile "shinken==$code_version"

    # The build root must not appear in the packages: first line of each script,
    # command in pyvenv.cfg. The scripts of activation are for a shell.
    rm -f "$venv"/bin/[Aa]ctivate* "$venv/.gitignore"
    # pip installs bottle.py there too, as a script. The commands would import this one
    # before the library, and root would leave a __pycache__ unknown to the packages.
    rm -f "$venv"/bin/*.py
    grep -rlIF "$root" "$venv/bin" "$venv/pyvenv.cfg" | while IFS= read -r file; do
        sed -i "s|$root/|/|g" "$file"
    done
fi

# --- Modules, scripts and commands -------------------------------------------
copy modules "$LIB/modules"
copy libexec "$LIB/libexec"
copy cli "$LIB/cli"
install -D -m 755 "$SRC/deploy/gen-certs.sh" "$root$LIB/gen-certs.sh"
# These scripts need the version of Python of the packages: python3 may be older
grep -rlE '^#!/usr/bin/env python3$' "$root$LIB/modules" "$root$LIB/libexec" "$root$LIB/cli" |
    while IFS= read -r file; do
        sed -i "1s|.*|#!$LIB/venv/bin/python3|" "$file"
    done
chmod -R u=rwX,go=rX "$root$LIB/modules" "$root$LIB/libexec" "$root$LIB/cli"
if (( with_python )); then
    # The daemons cannot write there, and root must not leave files unknown to the
    # package. "checked-hash": a corrected file is still read, and the date of the
    # files does not matter.
    "$venv/bin/python" -m compileall -q -s "$root" -p / --invalidation-mode checked-hash \
        "$venv/lib" "$root$LIB/modules" "$root$LIB/cli"
fi
mkdir -p "$root/usr/bin"
# Files, not links to the ones of the environment: SELinux reads the label of the file.
# In /usr/lib it is the one of a library: the daemons would stay in the domain of systemd,
# which cannot connect to them. -P: the other files of /usr/bin are not Python modules.
for command in "$SRC"/bin/shinken*; do
    sed "1s|.*|#!$LIB/venv/bin/python3 -P|" "$command" >"$root/usr/bin/${command##*/}"
    chmod 755 "$root/usr/bin/${command##*/}"
    rm -f "$venv/bin/${command##*/}"
done

# --- Configuration -----------------------------------------------------------
# Not the page that explains the directories to the users of the containers
copy etc /etc/shinken
etc=$root/etc/shinken
rm -r "$etc/README.md"
# The account of the administrator, when it is built from a tree in use
rm -f "$etc/notify_by_xmpp.ini"
rm -rf "$etc/certs" "$etc/ssh_keys"
mkdir "$etc/certs" "$etc/ssh_keys"
# Keys of the passive SSH receiver, that only the container image has
rm -rf "$etc/passive"
find "$etc" -type f -exec chmod 644 {} +

adapt() {
    # adapt FILE EXPRESSION: sed, which must change something
    sed -E -e "$2" "$etc/$1" >"$work/new"
    ! cmp -s "$work/new" "$etc/$1" || fail "nothing to adapt in etc/$1 with $2"
    cat "$work/new" >"$etc/$1"
}
for file in shinken.cfg daemons/{broker,poller,reactionner,receiver,scheduler}d.ini; do
    adapt "$file" "s|^modules_dir=.*|modules_dir=$LIB/modules|"
done
adapt resource.d/paths.cfg "s|^(.PLUGINSDIR.=).*|\1$LIB/libexec|"
if [[ $plugins_dir != /usr/lib/nagios/plugins ]]; then
    adapt resource.d/paths.cfg "s|^(.NAGIOSPLUGINSDIR.=).*|\1$plugins_dir|"
fi
if (( ! with_check_icmp )); then
    # The same thresholds. check_ping waits one second between two packets: 5, not 10
    adapt commands/check_host_alive.cfg \
        's/check_icmp( .*) -n 2$/check_ping\1 -p 2/; /^# check_icmp a besoin/,/compose\.yaml/c\
# check_ping lance la commande ping du système, ouverte à tous les comptes. Un hôte\
# qui ne répond pas au ping a besoin d'"'"'un autre check_command, par exemple check_tcp!22.
/^# un autre check_command/d'
    adapt commands/check_ping.cfg 's/check_icmp( .*) -n 10$/check_ping\1 -p 5/; s/10 paquets/5 paquets/'
fi
# In a container, the broker is another machine and its ports are published by Podman
adapt services/localhost.cfg 's/!broker!/!127.0.0.1!/'

# --- System ------------------------------------------------------------------
install -d "$root$unit_dir" "$root/usr/lib/sysusers.d" "$root/usr/lib/tmpfiles.d" \
    "$root/usr/share/man/man8" "$root/var/lib/shinken" "$root/var/log/shinken"
install -m 644 "$SRC"/packaging/systemd/* "$root$unit_dir/"
install -m 644 "$SRC/packaging/sysusers.d/shinken.conf" "$root/usr/lib/sysusers.d/"
install -m 644 "$SRC/packaging/tmpfiles.d/shinken.conf" "$root/usr/lib/tmpfiles.d/"
for page in "$SRC"/manpages/manpages/*.8; do
    gzip -9n <"$page" >"$root/usr/share/man/man8/${page##*/}.gz"
done

if grep -rlIF "$root" "$root"; then
    fail "the files above contain the path of the build root"
fi
