#!/bin/bash
# Installs the packages built by packaging/build.sh in a clean container that runs
# systemd, and checks what an administrator does with them: installation, valid
# configuration, six active units, a real check result, reload, upgrade, removal,
# and purge of the deb packages.
#
# Usage: integration/packages-lab.sh IMAGE DIRECTORY [DIRECTORY]
#   integration/packages-lab.sh docker.io/library/debian:13 dist/debian13
#
# The second directory contains the packages of another version: they are installed
# as the upgrade, then the first ones come back (rollback). Without it, the
# packages are upgraded by themselves.
#
#   PODMAN        the command, podman by default. The root user is needed for the
#                 sandbox of the units: PODMAN="sudo podman"
set -euo pipefail

ROLES=(scheduler poller reactionner broker receiver arbiter)
STATE=/var/lib/shinken

title() { echo "--- $* ---"; }
fail() { echo "FAILED: $*" >&2; exit 1; }

# ---------------------------------------------------------------- on the host
if [[ ${1:-} != --inside ]]; then
    (( $# == 2 || $# == 3 )) || { sed -n '2,/^set -e/{/^set/!s/^# \{0,1\}//p;}' "$0" >&2; exit 2; }
    read -ra podman <<<"${PODMAN:-podman}"
    lab=shinken-packages-lab-$$
    trap '"${podman[@]}" rm -f "$lab" >/dev/null 2>&1' EXIT
    # systemd is PID 1, once installed: the images do not all have it. NET_RAW and
    # ping_group_range are for the pings, a real machine has them.
    "${podman[@]}" run -d --name "$lab" --systemd=always --cap-add SYS_ADMIN,NET_RAW \
        --sysctl "net.ipv4.ping_group_range=0 2147483647" \
        --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
        --security-opt unmask=ALL --security-opt label=disable --stop-signal SIGRTMIN+3 \
        --entrypoint /bin/sh "$1" -euc '
        [ ! -e /etc/debian_version ] || {
            export DEBIAN_FRONTEND=noninteractive
            apt-get update -qq
            apt-get install -y -qq --no-install-recommends systemd-sysv dbus procps sudo man-db
            # The images for containers forbid to start the services
            rm -f /usr/sbin/policy-rc.d
        } >/dev/null 2>&1
        exec /sbin/init' >/dev/null
    "${podman[@]}" cp "$2" "$lab:/packages"
    if (( $# == 3 )); then "${podman[@]}" cp "$3" "$lab:/other-packages"; fi
    "${podman[@]}" cp "${BASH_SOURCE[0]}" "$lab:/packages-lab.sh"
    for (( i = 0; i < 90; i++ )); do
        state=$("${podman[@]}" exec "$lab" systemctl is-system-running 2>/dev/null) || true
        [[ ! $state =~ running|degraded ]] || break
        sleep 1
    done
    "${podman[@]}" exec "$lab" bash /packages-lab.sh --inside
    exit
fi

# ----------------------------------------------------------- in the container
diagnose() {
    local status=$?
    (( status == 0 )) || {
        systemctl --no-pager --failed || true
        journalctl --no-pager -n 150 -u 'shinken*' || true
    } >&2
}
trap diagnose EXIT
export LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive
sed -n 's/^PRETTY_NAME=//p' /etc/os-release
systemctl --version | head -n 1

if [[ -e /etc/debian_version ]]; then
    deb=1
    install_packages() { apt-get install -y -qq "$@" </dev/null >/tmp/install.log 2>&1; }
    # The administrator keeps the configuration files that he changed
    upgrade_with() {
        install_packages --reinstall --allow-downgrades -o Dpkg::Options::=--force-confold \
            "$1"/*.deb
    }
    remove_packages() { apt-get remove -y -qq 'shinken*' >/dev/null; }
    packages=(/packages/*.deb)
else
    deb=0
    install_packages() { dnf install -y -q "$@" >/tmp/install.log 2>&1; }
    # "dnf upgrade" refuses the same version, and "dnf downgrade" is one more command
    upgrade_with() { rpm -U --quiet --replacepkgs --oldpackage "$1"/*.rpm; }
    remove_packages() { dnf remove -y -q 'shinken*' >/dev/null; }
    packages=(/packages/*.rpm)
    # The monitoring plugins are in EPEL, and some of their dependencies in CRB
    if ! rpm -q --quiet --whatprovides nagios-plugins-ping; then
        dnf install -y -q epel-release "dnf-command(config-manager)" sudo
        dnf config-manager --set-enabled crb
    fi
fi

unit_states() {
    local role
    for role in "${ROLES[@]}"; do
        echo "$role $(systemctl is-active "shinken-$role")" \
            "$(systemctl is-enabled "shinken-$role" 2>&1)"
    done
}

wait_until_healthy() {
    # The six units are active, and their daemons answer
    local role deadline=$((SECONDS + 60))
    for role in "${ROLES[@]}"; do
        until systemctl -q is-active "shinken-$role" &&
                output=$(shinken-healthcheck --daemon "$role" 2>&1); do
            (( SECONDS < deadline )) || fail "shinken-$role: ${output:-inactive}"
            sleep 1
        done
        echo "$output"
    done
    for role in "${ROLES[@]}"; do
        [[ $(systemctl show -P NRestarts "shinken-$role") == 0 ]] ||
            fail "systemd had to start shinken-$role again"
    done
}

wait_for_checks() {
    # Each given service is OK in Livestatus, and the host is UP: its command is the one
    # of the packages. The plugins run now: the other results may come from the retention
    # file. The first check of localhost can come 5 minutes after the start
    local deadline=$((SECONDS + 100)) since service
    since=$(date +%s)
    while :; do
        report=$(shinken-healthcheck --no-color 2>&1) || true
        missing=''
        for service in "$@"; do
            grep -Eq "lab-host/$service +OK" <<<"$report" || missing+=" $service"
        done
        grep -Eq '^ +lab-host +UP' <<<"$report" || missing+=' lab-host'
        last=$(sed -nE 's|.*lab-host/date +OK +([0-9]+).*|\1|p' <<<"$report")
        [[ -n $missing || $last -lt $since ]] || break
        (( SECONDS < deadline )) || fail "no new OK result for$missing in: $report"
        sleep 1
    done
    grep lab-host <<<"$report"
}

# runuser is not in all the images
as_shinken() { systemd-run --quiet --pipe --wait -p User=shinken "$@"; }
permissions() { stat -c '%a %U:%G' "$1"; }
expect() { [[ $2 == "$3" ]] || fail "$1: $2 instead of $3"; }

title installation
install_packages "${packages[@]}" || { cat /tmp/install.log; fail "installation"; }
expect "account" "$(getent passwd shinken | cut -d: -f6,7)" "/var/lib/shinken:/usr/sbin/nologin"
expect "secret" "$(permissions /etc/shinken/shared_secret)" "640 root:shinken"
expect "configuration" "$(permissions /etc/shinken)" "750 root:shinken"
expect "state" "$(permissions $STATE)" "750 shinken:shinken"
expect "logs" "$(permissions /var/log/shinken)" "750 shinken:shinken"
shinken-secret check
man -w shinken-arbiter shinken-poller 2>/dev/null || true

title "configuration"
as_shinken shinken-arbiter -v -c /etc/shinken/shinken.cfg | tail -n 1

title "units"
# IPv6: said by systemd in a container without it. The images have no man page.
problems=$(systemd-analyze verify --man=no /usr/lib/systemd/system/shinken* 2>&1 |
    grep -v IPv6 || true)
expect "systemd-analyze verify" "$problems" ""
for role in "${ROLES[@]}"; do
    systemd-analyze security --no-pager "shinken-$role.service" | tail -n 1
done

title "six daemons"
if (( ! deb )); then
    # As usual, the installation of a rpm starts nothing
    expect "units after the installation" "$(unit_states | cut -d' ' -f2,3 | sort -u)" \
        "inactive disabled"
    systemctl enable -q --now shinken.target "${ROLES[@]/#/shinken-}"
fi
wait_until_healthy
expect "enabled units" "$(unit_states | cut -d' ' -f3 | sort -u)" enabled

title "a check result, after a reload"
# shellcheck disable=SC2016
plugins=$(sed -n 's/^\$NAGIOSPLUGINSDIR\$=//p' /etc/shinken/resource.d/paths.cfg)
services=(date ping load)
cat >/etc/shinken/hosts/lab.cfg <<'CFG'
define command {
    command_name    lab
    command_line    $ARG1$
}
define host {
    use             generic-host
    host_name       lab-host
    address         127.0.0.1
    check_command   check_host_alive
}
CFG
add_service() {
    printf 'define service {\n use generic-service\n host_name lab-host\n
        service_description %s\n check_command lab!%s\n check_interval 1\n}\n' "$1" "$2" \
        >>/etc/shinken/hosts/lab.cfg
}
add_service date '/bin/date +%s'
# shellcheck disable=SC2016
add_service ping '$NAGIOSPLUGINSDIR$/check_ping -H 127.0.0.1 -w 500,50% -c 900,90% -p 1'
# shellcheck disable=SC2016
add_service load '$NAGIOSPLUGINSDIR$/check_load -w 500,500,500 -c 900,900,900'
# What the sandbox of the other units would break: capability of a file, and sudo
if (( deb )) && [[ -x $plugins/check_icmp ]]; then
    services+=(icmp)
    # shellcheck disable=SC2016
    add_service icmp '$NAGIOSPLUGINSDIR$/check_icmp -H 127.0.0.1'
fi
if command -v sudo >/dev/null; then
    services+=(sudo)
    echo 'shinken ALL=(root) NOPASSWD: /usr/bin/id -u' >/etc/sudoers.d/shinken-lab
    add_service sudo '/usr/bin/sudo -n /usr/bin/id -u'
else
    echo "sudo is not installed: not checked"
fi
sed -i -E 's/^(max_(service|host)_check_spread)=.*/\1=0/' /etc/shinken/shinken.cfg
main_pid() { systemctl show -P MainPID shinken-arbiter; }
reload_with() {
    # The given command stops the arbiter, and systemd starts it again
    local before now i
    before=$(main_pid)
    "$@"
    for (( i = 0; i < 30; i++ )); do
        now=$(main_pid)
        [[ $now == 0 || $now == "$before" ]] || return 0
        sleep 1
    done
    fail "the arbiter did not restart"
}
# As the reload command does, in the sandbox of the arbiter
reload_with as_shinken shinken-reload
wait_for_checks "${services[@]}"

title "a reload by root"
refused_reload() {
    # Valid for root, but the arbiter would not start with this file
    local output arbiter
    arbiter=$(main_pid)
    if output=$(shinken-reload 2>&1) || [[ $output != *"$1"* ]]; then
        fail "shinken-reload accepts a file that the arbiter cannot read: $output"
    fi
    expect "arbiter after a refused reload" "$(main_pid)" "$arbiter"
}
install -m 600 /dev/null /etc/shinken/hosts/private.cfg
refused_reload private.cfg
rm /etc/shinken/hosts/private.cfg
chmod 600 /etc/shinken/shared_secret
refused_reload shared_secret
chmod 640 /etc/shinken/shared_secret
reload_with shinken-reload

files_kept() {
    # What an upgrade must not change
    sha256sum /etc/shinken/shared_secret /etc/shinken/shinken.cfg /etc/shinken/hosts/lab.cfg
    cat $STATE/administrator
    permissions /etc/shinken/shared_secret
}
echo "kept" >$STATE/administrator
before=$(files_kept)

version() { if (( deb )); then dpkg-query -W shinken; else rpm -q shinken; fi; }
check_upgrade() {
    upgrade_with "$1" || { cat /tmp/install.log; fail "upgrade with $1"; }
    version
    expect "files after the upgrade" "$(files_kept)" "$before"
    wait_until_healthy
    [[ -s $STATE/retention.dat ]] || fail "the scheduler did not save its state"
    wait_for_checks "${services[@]}"
}
if [[ -d /other-packages ]]; then
    title "upgrade to the other version"
    check_upgrade /other-packages
    title "rollback"
    check_upgrade /packages
else
    title "upgrade by the same version"
    check_upgrade /packages
fi

title "clean stop"
systemctl stop 'shinken-*.service'
for role in "${ROLES[@]}"; do
    expect "end of shinken-$role" "$(systemctl show -P Result "shinken-$role")" success
done
systemctl start shinken.target
wait_until_healthy

title "removal"
# Root must not leave compiled files behind
shinken-arbiter --version
remove_packages
expect "daemons after the removal" "$(find /proc -maxdepth 1 -user shinken 2>/dev/null)" ""
for path in /usr/bin/shinken-arbiter /usr/lib/systemd/system/shinken-arbiter.service \
        /usr/lib/shinken; do
    [[ ! -e $path ]] || fail "$path is still there after the removal"
done
[[ -s $STATE/retention.dat && -s /etc/shinken/shared_secret ]] ||
    fail "the removal lost the state or the secret"
grep -rq 'max_host_check_spread=0' /etc/shinken || fail "the removal lost the configuration"

if (( deb )); then
    title "purge"
    apt-get purge -y -qq 'shinken*' >/dev/null
    for path in /etc/shinken/shared_secret /etc/shinken/shinken.cfg $STATE /var/log/shinken; do
        [[ ! -e $path ]] || fail "$path is still there after the purge"
    done
    # Only what the administrator added
    expect "files after the purge" "$(find /etc/shinken -type f)" /etc/shinken/hosts/lab.cfg
fi
title "all the steps succeeded"
