#!/bin/bash
# Installs the quadlets as deploy/README.md says, for an ordinary user, on a machine
# with systemd and Podman 5: a container of Debian 13 plays this machine. Checks that
# the six units start, real checks (ping, HTTP) reach Livestatus, a problem sends one
# e-mail, a killed container comes back, a broken configuration is not loaded, and a
# reboot starts everything again without a login: the acknowledgement, the downtime
# and the comment are still there, and nobody gets a second e-mail.
#
# Usage: integration/quadlet-lab.sh [IMAGE]
#   IMAGE    image of Shinken that is already there; without it, it is built
#   PODMAN   the command, podman by default. The root user is needed, for containers
#            in a container: PODMAN="sudo podman"
set -euo pipefail

VERSION=2.4.3
ROLES=(scheduler poller reactionner receiver broker arbiter)

title() { echo "--- $* ---"; }
fail() { echo "FAILED: $*" >&2; exit 1; }

# ---------------------------------------------------------------- on the host
if [[ ${1:-} != --inside ]]; then
    root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
    read -ra podman <<<"${PODMAN:-podman}"
    lab=shinken-quadlet-lab-$$
    image=${1:-localhost/shinken:$VERSION}
    work=$(mktemp -d)
    # -v: the containers of the user are in an anonymous volume
    trap '"${podman[@]}" rm -f -v "$lab" >/dev/null 2>&1; rm -rf "${work:?}"' EXIT
    (( $# )) || "${podman[@]}" build --format docker --tag "$image" \
        --file "$root/Containerfile" "$root"
    # As an archive: the user of the machine does not see the images of this host
    "${podman[@]}" save "$image" >"$work/image.tar"

    # /home is a volume, since an overlay on an overlay is refused. --no-hosts: the
    # host.containers.internal of this container is not the one of its containers.
    "${podman[@]}" run -d --name "$lab" --privileged --systemd=always --no-hosts \
        --volume /home --stop-signal SIGRTMIN+3 docker.io/library/debian:13 sh -euc '
        [ -e /sbin/init ] || {
            export DEBIAN_FRONTEND=noninteractive
            apt-get update -qq
            apt-get install -y -qq systemd-sysv podman python3 procps
            # The images for containers forbid to start the services
            rm -f /usr/sbin/policy-rc.d
        } >/dev/null 2>&1
        # It would change the kernel of the host
        ln -sf /dev/null /etc/systemd/system/systemd-sysctl.service
        exec /sbin/init' >/dev/null
    "${podman[@]}" exec "$lab" mkdir /lab
    for path in "$work/image.tar" "$root"/{etc,plugins-local,deploy,integration}; do
        "${podman[@]}" cp "$path" "$lab:/lab/"
    done
    for step in install reboot; do
        for (( i = 0; i < 300; i++ )); do
            state=$("${podman[@]}" exec "$lab" systemctl is-system-running 2>/dev/null) || true
            [[ ! $state =~ running|degraded ]] || break
            sleep 1
        done
        "${podman[@]}" exec "$lab" bash /lab/integration/quadlet-lab.sh --inside "$step"
        [[ $step == reboot ]] || {
            title "reboot"
            "${podman[@]}" restart --time 120 "$lab" >/dev/null
        }
    done
    title "all the steps succeeded"
    exit
fi

# ------------------------------------------------------------- in the machine
USER_NAME=supervision
HOME_DIR=/home/$USER_NAME
MAILS=/var/lib/lab/mails
PAGES=/var/lib/lab/pages
ETC=$HOME_DIR/shinken/etc

# In the session of the user, as after a login by ssh
as_user() {
    systemd-run --quiet --user --machine="$USER_NAME@.host" --pipe --wait --collect \
        --working-directory="$HOME_DIR" bash -c "$1"
}

diagnose() {
    local status=$?
    (( status == 0 )) || {
        as_user "podman ps -a; systemctl --user --no-pager list-units 'shinken*'
            podman exec shinken-broker shinken-healthcheck --no-color" || true
        journalctl --no-pager -n 200 _UID="$(id -u "$USER_NAME")" |
            grep -v 'health_status\|INFO:' || true
    } >&2
}
trap diagnose EXIT

wait_for() {
    # $1 = seconds, $2 = what is expected, the rest = command that must succeed
    local start=$SECONDS limit=$1 what=$2
    shift 2
    until "$@"; do
        (( SECONDS - start < limit )) || fail "$what: not after $limit seconds"
        sleep 2
    done
    echo "$what: $(( SECONDS - start )) s"
}

six_healthy() {
    [[ $(as_user "podman ps --filter health=healthy --format '{{.Names}}'" |
        grep -c '^shinken-') == "${#ROLES[@]}" ]]
}
id_of() { as_user "podman inspect --format '{{.Id}}' shinken-$1 2>/dev/null" || true; }
another_container() { local id; id=$(id_of "$1"); [[ -n $id && $id != "$2" ]]; }

livestatus() {
    # The answer has one line for each object
    python3 - "$1" <<'PYTHON'
import socket, sys
with socket.create_connection(("127.0.0.1", 50000), timeout=20) as sock:
    sock.sendall((sys.argv[1] + "\n\n").encode())
    sock.shutdown(socket.SHUT_WR)
    print(sock.makefile(encoding="utf-8").read(), end="")
PYTHON
}
send() { livestatus "COMMAND [$(date +%s)] $1"; }
service() {
    livestatus "GET services
Columns: state acknowledged scheduled_downtime_depth current_notification_number comments
Filter: host_name = lab
Filter: description = $1" 2>/dev/null
}
# shellcheck disable=SC2053  # the second argument is a pattern
service_is() { [[ $(service "$1") == $2 ]]; }
problem_mails() {
    { grep -l "^Subject: WARNING .*service $1 " "$MAILS"/*.eml 2>/dev/null || true; } | wc -l
}
one_mail() { (( $(problem_mails "$1") == 1 )); }

states_kept() {
    # state;acknowledged;downtimes;notifications;comments
    service_is Acknowledged '1;1;0;1;?*' && service_is Downtime '1;0;1;0;?*' &&
        service_is Comment '0;0;0;0;?*'
}

if [[ $2 == install ]]; then
    title "machine"
    sed -n 's/^PRETTY_NAME=//p' /etc/os-release
    podman --version
    # No udev in a container: the device keeps the permissions of the host
    echo 'z /dev/net/tun 0666 - - -' >/etc/tmpfiles.d/tun.conf
    systemd-tmpfiles --create tun.conf
    # The AppArmor profile that a host has for /usr/bin/pasta applies here too, and refuses
    # the signal of a Podman in a container: the last unit of the network ends badly.
    # Podman looks in this directory first, that no profile names.
    install -D --target-directory=/usr/local/libexec/podman /usr/bin/pasta*
    # As doc/exploitation/01-installation.md says for a rootless Podman: the pings, and
    # the target that each unit waits for, 90 seconds when nothing starts it
    echo 'net.ipv4.ping_group_range = 0 2147483647' >/etc/sysctl.d/60-ping.conf
    sysctl --quiet --load=/etc/sysctl.d/60-ping.conf
    systemctl add-wants --quiet multi-user.target network-online.target
    systemctl start network-online.target
    mkdir -p "$MAILS" "$PAGES"
    touch "$PAGES"/{acknowledged,downtime,comment}
    for unit in "lab-http|-m http.server 80 --directory $PAGES" \
            "lab-smtp|/lab/integration/smtp_sink.py --host 0.0.0.0 --port 25 --outdir $MAILS"; do
        printf '[Service]\nExecStart=/usr/bin/python3 %s\n[Install]\nWantedBy=multi-user.target\n' \
            "${unit#*|}" >"/etc/systemd/system/${unit%%|*}.service"
        systemctl enable --quiet --now "${unit%%|*}"
    done

    title "installation of deploy/README.md"
    useradd --create-home --shell /bin/bash "$USER_NAME"
    loginctl enable-linger "$USER_NAME"
    wait_for 60 "session of the user" as_user true
    cp -r /lab "$HOME_DIR/shinken-src"
    chown -R "$USER_NAME:" "$HOME_DIR/shinken-src"
    as_user "podman load --quiet --input shinken-src/image.tar
        podman tag \$(podman images --quiet | head -n 1) localhost/shinken:$VERSION
        cd shinken-src
        mkdir -p ~/shinken
        cp -a etc plugins-local ~/shinken/
        mkdir -p ~/.config/containers/systemd
        cp deploy/quadlet/* ~/.config/containers/systemd/"
    # shellcheck disable=SC2016
    sed -i 's/^\$SMTP_HOST\$=.*/$SMTP_HOST$=host.containers.internal/' \
        "$ETC/resource.d/notifications.cfg"
    sed -i -E 's/^(max_(service|host)_check_spread)=.*/\1=0/' "$ETC/shinken.cfg"
    {
        printf 'define host {\n use generic-host\n host_name lab\n'
        printf ' address host.containers.internal\n check_interval 1\n}\n'
        while read -r name check; do
            printf 'define service {\n use generic-service\n host_name lab\n'
            printf ' service_description %s\n' "$name"
            printf ' check_command %s\n check_interval 1\n max_check_attempts 1\n}\n' "$check"
        done <<<"Ping check_ping!500,50%!900,90%
Acknowledged check_http!/acknowledged
Downtime check_http!/downtime
Comment check_http!/comment"
    } >"$ETC/hosts/lab.cfg"
    as_user "systemctl --user daemon-reload
        time systemctl --user start shinken-arbiter.service"
    wait_for 60 "six healthy containers" six_healthy
    # The status page and Livestatus are for this machine only
    published=$(as_user "podman ps --format '{{.Ports}}'" | tr ',' '\n' | grep -e '->' |
        grep -v '127\.0\.0\.1:' || true)
    [[ -z $published ]] || fail "ports open to the network: $published"

    title "real checks"
    for name in Ping Acknowledged Downtime Comment; do
        wait_for 120 "$name is OK" service_is "$name" '0;0;0;0;'
    done

    title "a problem and its e-mail"
    now=$(date +%s)
    send "SCHEDULE_SVC_DOWNTIME;lab;Downtime;$now;$((now + 86400));1;0;0;alice;works"
    send "ADD_SVC_COMMENT;lab;Comment;1;alice;to keep"
    wait_for 60 "downtime" service_is Downtime '0;0;1;0;?*'
    rm "${PAGES:?}/acknowledged" "${PAGES:?}/downtime"
    wait_for 150 "one e-mail" one_mail Acknowledged
    send "ACKNOWLEDGE_SVC_PROBLEM;lab;Acknowledged;2;0;1;alice;seen"
    wait_for 150 "acknowledgement, downtime and comment" states_kept

    title "a killed container comes back"
    # A killed scheduler loses what follows its last save: it saves when it stops
    as_user "systemctl --user restart shinken-scheduler"
    for role in poller scheduler; do
        before=$(id_of "$role")
        as_user "podman kill shinken-$role" >/dev/null
        wait_for 120 "another shinken-$role" another_container "$role" "$before"
    done
    wait_for 180 "six healthy containers" six_healthy
    wait_for 120 "acknowledgement, downtime and comment" states_kept

    title "reload"
    printf 'define host {\n use generic-host\n host_name broken\n address 127.0.0.1\n
        check_command nothing\n}\n' >"$ETC/hosts/broken.cfg"
    before=$(id_of arbiter)
    if as_user "podman exec shinken-arbiter shinken-reload"; then
        fail "shinken-reload accepts a broken configuration"
    fi
    [[ $(id_of arbiter) == "$before" ]] || fail "the broken configuration stopped the arbiter"
    sed 's/broken/added/; /check_command/d' "$ETC/hosts/broken.cfg" >"$ETC/hosts/added.cfg"
    rm "${ETC:?}/hosts/broken.cfg"
    as_user "podman exec shinken-arbiter shinken-reload"
    added() {
        [[ $(livestatus $'GET hosts\nColumns: name\nFilter: name = added' 2>/dev/null) == added ]]
    }
    wait_for 180 "the added host" added
    wait_for 180 "six healthy containers" six_healthy
else
    # Nobody logs in: the units start with the machine
    wait_for 400 "six healthy containers" six_healthy
    wait_for 120 "acknowledgement, downtime and comment" states_kept
    since=$(date +%s)
    checked_again() {
        (( $(livestatus $'GET services\nColumns: last_check\nFilter: host_name = lab
Filter: description = Acknowledged') > since ))
    }
    wait_for 150 "a new check" checked_again
    states_kept || fail "a check changed the states: $(service Acknowledged)"
    one_mail Acknowledged || fail "$(problem_mails Acknowledged) e-mails for one problem"
    (( $(problem_mails Downtime) == 0 )) || fail "an e-mail for a problem in downtime"

    title "clean stop"
    left=$(as_user "systemctl --user stop 'shinken-*'
        podman ps --all --format '{{.Names}}'")
    [[ -z $left ]] || fail "containers after the stop: $left"
    for role in "${ROLES[@]}"; do
        result=$(as_user "systemctl --user show -P Result shinken-$role")
        [[ $result == success ]] || fail "end of shinken-$role: $result"
    done
fi
