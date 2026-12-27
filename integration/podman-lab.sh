#!/bin/bash
# Runs the six daemons in containers with the options of compose.yaml, and
# checks that: real checks reach Livestatus and the status page, the shipped HTTPS
# commands judge a certificate as documented, a reload with a broken configuration
# changes nothing, a valid one restarts the arbiter, and all containers stop with
# the exit code 0.
#
# SHINKEN_LAB_IMAGE: tag of the image. It is built first, unless
# SHINKEN_LAB_BUILD=0 (image already there).
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
IMAGE=${SHINKEN_LAB_IMAGE:-localhost/shinken:integration}
NETWORK=${SHINKEN_LAB_NETWORK:-shinken-integration}
CONFIG_DIR=$(mktemp -d)
STATE_DIR=$(mktemp -d)
SSH_DIR=$(mktemp -d)
CONTAINERS=(lab-arbiter lab-scheduler lab-poller lab-reactionner lab-broker lab-receiver
    lab-http lab-https lab-sshtarget lab-passive-ssh)

cleanup() {
    local status=$?
    if (( status != 0 )); then
        echo "--- container status ---" >&2
        podman ps -a --filter "network=${NETWORK}" >&2 || true
        echo "--- web status ---" >&2
        curl -fsS http://127.0.0.1:18080/api/status >&2 || true
        for container in "${CONTAINERS[@]}"; do
            echo "--- ${container} logs ---" >&2
            podman logs "$container" >&2 || true
            podman top "$container" >&2 || true
        done
        # The files of the daemons are closed to the other users of the host: read
        # them as root of the container. Not the shared secret.
        podman run --rm --user 0 -v "$STATE_DIR:/state:ro,z" "$IMAGE" \
            find /state -type f ! -name '*shared_secret*' -printf '--- %P ---\n' \
            -exec cat {} ';' >&2 || true
    fi
    for container in "${CONTAINERS[@]}"; do
        podman rm -f -v "$container" >/dev/null 2>&1 || true
    done
    podman network rm "$NETWORK" >/dev/null 2>&1 || true
    # The poller's key is chowned inside the user namespace: removed from inside it.
    podman unshare rm -rf "$CONFIG_DIR" "$STATE_DIR" "$SSH_DIR" 2>/dev/null \
        || rm -rf "$CONFIG_DIR" "$STATE_DIR" "$SSH_DIR"
    exit "$status"
}
trap cleanup EXIT

cp -a "$ROOT_DIR/etc/." "$CONFIG_DIR/"

# Addresses, modules_dir and the status web UI are adapted by the image
# entrypoint itself (SHINKEN_CONTAINER_DNS=1, SHINKEN_STATUS_WEBUI=1), exactly
# as in compose.yaml: only test-specific settings are changed here.
sed -i -E 's/^max_service_check_spread=.*/max_service_check_spread=0/' "$CONFIG_DIR/shinken.cfg"
sed -i -E 's/^max_host_check_spread=.*/max_host_check_spread=0/' "$CONFIG_DIR/shinken.cfg"

# --- SSH (doc/admin/recettes/linux-ssh.md, doc/admin/recettes/passif-ssh.md)
# Active: the poller's key ($SSHKEY$), restricted on the target by a forced
# command; made readable by the container user as documented.
ssh-keygen -q -t ed25519 -N "" -f "$CONFIG_DIR/ssh_keys/id_ed25519" -C lab-supervision
podman unshare chown 10001:10001 "$CONFIG_DIR/ssh_keys/id_ed25519" 2>/dev/null \
    || chmod 644 "$CONFIG_DIR/ssh_keys/id_ed25519"
sed -i -E 's/^\$SSHUSER\$=.*/$SSHUSER$=shinken/' "$CONFIG_DIR/resource.d/ssh.cfg"
chmod 755 "$SSH_DIR"
install -d -m 0755 "$SSH_DIR/target" "$SSH_DIR/client" "$CONFIG_DIR/passive"
install -m 0755 "$ROOT_DIR/contrib/checks/ssh/shinken-checks" "$SSH_DIR/target/shinken-checks"
install -m 0755 "$ROOT_DIR/integration/lab-sshtarget.sh" "$SSH_DIR/target/run-sshd.sh"
echo "restrict,command=\"/opt/sshtarget/shinken-checks\" $(cat "$CONFIG_DIR/ssh_keys/id_ed25519.pub")" \
    >"$SSH_DIR/target/authorized_keys"
# Passive: a client key bound to one Shinken host.
ssh-keygen -q -t ed25519 -N "" -f "$SSH_DIR/client/id_client" -C lab-client
chmod 644 "$SSH_DIR/client/id_client"
echo "environment=\"SHINKEN_PASSIVE_HOST=integration-passive\" $(cat "$SSH_DIR/client/id_client.pub")" \
    >"$CONFIG_DIR/passive/authorized_keys"

cat >"$CONFIG_DIR/commands/integration-lab.cfg" <<'EOF'
define command {
    command_name    integration-host
    command_line    /usr/local/bin/python /opt/shinken-integration/check_lab.py host $HOSTADDRESS$ /var/lib/shinken/integration-checks.log
}

define command {
    command_name    integration-http
    command_line    /usr/local/bin/python /opt/shinken-integration/check_lab.py http $HOSTADDRESS$ /var/lib/shinken/integration-checks.log
}

define command {
    command_name    integration-fail
    command_line    /usr/local/bin/python /opt/shinken-integration/check_lab.py fail $HOSTADDRESS$ /var/lib/shinken/integration-checks.log
}
EOF

cat >"$CONFIG_DIR/hosts/integration-lab.cfg" <<'EOF'
define host {
    use                 generic-host
    host_name           integration-sshtarget
    address             sshtarget
    check_command       integration-host
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}

define host {
    use                 generic-host
    host_name           integration-passive
    address             lab-http
    check_command       integration-host
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}

define host {
    use                 generic-host
    host_name           integration-http
    alias               Podman integration HTTP target
    address             lab-http
    check_command       integration-host
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}

define host {
    use                 generic-host
    host_name           integration-broker
    alias               Podman integration broker target
    address             broker
    check_command       integration-host
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}
EOF

cat >"$CONFIG_DIR/services/integration-lab.cfg" <<'EOF'
define service {
    use                 generic-service
    host_name           integration-sshtarget
    service_description Load via SSH
    check_command       check_by_ssh!load
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}

define service {
    use                 generic-service
    host_name           integration-sshtarget
    service_description Forbidden via SSH
    check_command       check_by_ssh!reboot
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}

define service {
    use                 passive-service
    host_name           integration-passive
    service_description Backup
}

define service {
    use                 generic-service
    host_name           integration-http
    service_description HTTP endpoint
    check_command       integration-http
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}

define service {
    use                 generic-service
    host_name           integration-broker
    service_description DNS resolution
    check_command       integration-host
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}

define service {
    use                 generic-service
    host_name           integration-http
    service_description Intentional critical
    check_command       integration-fail
    check_interval      1
    retry_interval      1
    max_check_attempts  1
}
EOF

cd "$ROOT_DIR"
if [[ ${SHINKEN_LAB_BUILD:-1} != 0 ]]; then
    podman build --format docker --tag "$IMAGE" --file Containerfile .
fi
podman network create "$NETWORK" >/dev/null

# One data directory for all, as the shinken-data volume of compose.yaml: the
# containers share the secret that the first one creates there.
install -d -m 0777 "$STATE_DIR/data"
for role in arbiter scheduler poller reactionner broker receiver; do
    install -d -m 0777 "$STATE_DIR/$role/log"
done

common_args=(
    --network "$NETWORK"
    --security-opt no-new-privileges
    --security-opt apparmor=unconfined
    --cap-drop ALL
    --read-only
    --tmpfs /tmp:mode=1777
    --tmpfs /run/shinken:mode=1777
    --memory 1g
    --pids-limit 1024
    --stop-timeout 60
    -e SHINKEN_CONTAINER_DNS=1
    -e SHINKEN_STATUS_WEBUI=1
    -e TZ=Europe/Paris
    -v "$CONFIG_DIR:/etc/shinken:ro,z"
    -v "$ROOT_DIR/integration:/opt/shinken-integration:ro,z"
    -v "$STATE_DIR/data:/var/lib/shinken:z"
)

run_daemon() {
    local role=$1
    shift
    podman run -d --name "lab-$role" --network-alias "$role" --restart always \
        "${common_args[@]}" \
        -v "$STATE_DIR/$role/log:/var/log/shinken:Z" \
        "$@" "$IMAGE" "$role" >/dev/null
}

podman run -d --name lab-http --network "$NETWORK" "$IMAGE" \
    shell -c 'python -m http.server 8000 --bind 0.0.0.0 --directory /usr/local/lib/shinken/libexec' >/dev/null

run_daemon scheduler
run_daemon poller
run_daemon reactionner
run_daemon broker -p 127.0.0.1:18080:8080 -p 127.0.0.1:15000:50000
run_daemon receiver

# A monitored Linux host: unprivileged sshd on port 22 + forced command.
podman run -d --name lab-sshtarget --network "$NETWORK" --network-alias sshtarget \
    --security-opt no-new-privileges --cap-drop ALL \
    --sysctl net.ipv4.ip_unprivileged_port_start=22 -e SSH_PORT=22 \
    -v "$SSH_DIR/target:/opt/sshtarget:ro" "$IMAGE" shell /opt/sshtarget/run-sshd.sh >/dev/null

# Passive receiver, with the options of compose.yaml. Its own anonymous volume
# for /var/lib/shinken: the lab's 0777 state directory would make sshd's
# StrictModes reject authorized_keys.
podman run -d --name lab-passive-ssh --network "$NETWORK" --network-alias passive-ssh \
    --security-opt no-new-privileges --security-opt apparmor=unconfined --cap-drop ALL \
    --read-only --tmpfs /tmp:mode=1777 --tmpfs /run/shinken:mode=1777 \
    -e SHINKEN_CONTAINER_DNS=1 -e TZ=Europe/Paris -e SHINKEN_PASSIVE_LIVESTATUS=broker:50000 \
    -v "$CONFIG_DIR:/etc/shinken:ro,z" -v /var/lib/shinken \
    "$IMAGE" passive-ssh >/dev/null

podman run --rm "${common_args[@]}" \
    -v "$STATE_DIR/arbiter/log:/var/log/shinken:Z" \
    "$IMAGE" check
run_daemon arbiter

# The secret created by the first container is valid, and nothing is answered to
# a request without it.
podman exec lab-arbiter shinken-secret check --file /var/lib/shinken/shared_secret
anonymous=$(podman exec -i lab-arbiter python3 - <<'PYTHON'
import urllib.error, urllib.request
for host, port in (("scheduler", 7768), ("poller", 7771), ("reactionner", 7769),
                   ("broker", 7772), ("receiver", 7773)):
    try:
        urllib.request.urlopen("http://%s:%d/get_running_id" % (host, port), timeout=10)
        print(host, "answers")
    except urllib.error.HTTPError as exp:
        if exp.code != 401:
            print(host, exp.code)
PYTHON
)
if [[ -n $anonymous ]]; then
    echo "Requests without the shared secret are not refused with 401: $anonymous" >&2
    exit 1
fi

wait_until_ready() {
    local deadline=$((SECONDS + 120))
    while (( SECONDS < deadline )); do
        all_running=1
        for container in lab-arbiter lab-scheduler lab-poller lab-reactionner lab-broker lab-receiver \
                lab-http lab-sshtarget lab-passive-ssh; do
            if [[ $(podman inspect -f '{{.State.Running}}' "$container" 2>/dev/null || true) != true ]]; then
                all_running=0
                break
            fi
        done

        # Push a passive result over SSH, as a client would. Re-pushed every round
        # until the status shows it: "forwarded" only means accepted by Livestatus.
        if ! grep -q 'lab passive result' <<<"${status_json:-}"; then
            push_output=$(podman run --rm --network "$NETWORK" -v "$SSH_DIR/client:/opt/client:ro" \
                "$IMAGE" shell -c 'cp /opt/client/id_client /tmp/k && chmod 600 /tmp/k &&
                    printf "integration-passive\tBackup\t1\tWARNING - lab passive result\n" |
                    ssh -T -p 2222 -i /tmp/k -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
                        -o UserKnownHostsFile=/tmp/kh shinken@passive-ssh' 2>&1 || true)
        fi

        markers=$(podman exec lab-poller cat /var/lib/shinken/integration-checks.log 2>/dev/null || true)
        status_json=$(curl -fsS http://127.0.0.1:18080/api/status 2>/dev/null || true)
        dashboard=$(curl -fsS http://127.0.0.1:18080/ 2>/dev/null || true)
        livestatus=$(python3 "$ROOT_DIR/bin/shinken-healthcheck" --port 15000 --no-color 2>/dev/null || true)
        healthy=1
        unhealthy=""
        for role in scheduler poller reactionner broker receiver arbiter; do
            if ! health_output=$(podman exec "lab-$role" shinken-healthcheck --daemon auto 2>&1); then
                healthy=0
                unhealthy+="${role}(${health_output//[$'\n']/ }) "
            fi
        done

        # Record every unmet condition, so a timeout says which one blocked.
        pending=""
        (( all_running )) || pending+=" not-all-running"
        (( healthy )) || pending+=" healthcheck:${unhealthy}"
        grep -Eq 'integration-http/Intentional critical +CRITICAL' <<<"$livestatus" \
            || pending+=" livestatus-report"
        grep -q '^host-ok lab-http ' <<<"$markers" || pending+=" marker:host-ok-lab-http"
        grep -q '^host-ok broker ' <<<"$markers" || pending+=" marker:host-ok-broker"
        grep -q '^http-ok lab-http 200$' <<<"$markers" || pending+=" marker:http-ok"
        grep -q '^critical-seen lab-http$' <<<"$markers" || pending+=" marker:critical-seen"
        for expected in integration-http integration-broker 'HTTP endpoint' 'DNS resolution' 'Intentional critical'; do
            grep -q "$expected" <<<"$status_json" || pending+=" status:${expected// /_}"
        done
        grep -q '<title>Shinken Status</title>' <<<"$dashboard" || pending+=" dashboard-title"
        ssh_status=$(python3 "$ROOT_DIR/integration/check_lab_status.py" <<<"${status_json:-{\}}" 2>&1) \
            || pending+=" ssh-checks"

        if [[ -z $pending ]]; then
            return 0
        fi
        sleep 2
    done

    echo "Integration checks and web status did not complete within 120 seconds." >&2
    echo "Unmet conditions at the last round:${pending:- none recorded}" >&2
    echo "--- SSH active / passive checks ---" >&2
    echo "${ssh_status:-not evaluated}" >&2
    echo "--- last passive push ---" >&2
    echo "${push_output:-never attempted}" >&2
    echo "--- livestatus report ---" >&2
    echo "${livestatus:-empty}" >&2
    echo "--- arbiter listening sockets (hex address:port, state 0A) ---" >&2
    podman exec lab-arbiter sh -c 'grep " 0A " /proc/net/tcp /proc/net/tcp6' >&2 || true
    return 1
}

send_command() {
    # As Thruk does: an external command through Livestatus
    python3 - "$1" <<'PYTHON'
import socket, sys, time
with socket.create_connection(("127.0.0.1", 15000), timeout=10) as sock:
    sock.sendall(("COMMAND [%d] %s\n\n" % (time.time(), sys.argv[1])).encode())
    sock.shutdown(socket.SHUT_WR)
    sock.recv(1)
PYTHON
}

arbiter_restarts() {
    podman inspect -f '{{.RestartCount}}' lab-arbiter
}

wait_until_arbiter_restarts() {
    local deadline=$((SECONDS + 60))
    until [[ $(arbiter_restarts) != 0 ]]; do
        if (( SECONDS > deadline )); then
            echo "The arbiter did not restart with a valid configuration." >&2
            return 1
        fi
        sleep 1
    done
}

wait_until_ready
echo "Distributed Shinken integration and broker web UI succeeded."
echo "$markers"
echo "$status_json"
podman ps --filter "network=${NETWORK}"

echo "--- shipped HTTPS commands ---"
# Port 443, that the commands use. The certificate is self-signed.
podman run -d --name lab-https --network "$NETWORK" --user 0 --entrypoint sh "$IMAGE" -ec '
    cd /tmp
    openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 \
        -subj /CN=lab-https -addext subjectAltName=DNS:lab-https
    exec openssl s_server -accept 443 -cert cert.pem -key key.pem -www' >/dev/null
for _ in {1..30}; do
    podman exec lab-https sh -c 'grep -q ":01BB .* 0A " /proc/net/tcp /proc/net/tcp6' && break
    sleep 1
done
podman exec lab-https cat /tmp/cert.pem \
    | podman exec -i lab-poller sh -c 'cat >/tmp/lab-https.pem'

check_https() {
    # The shipped command $1 with the argument $2 must give the exit code $3 (with the
    # option $4 at the end)
    local line output code=0
    line=$(sed -n "/command_name  *$1\$/{n;s/.*command_line  *//p}" etc/commands/check_http.cfg)
    line=${line//'$NAGIOSPLUGINSDIR$'//usr/lib/nagios/plugins}
    line=${line//'$HOSTADDRESS$'/lab-https}
    line=${line//'$ARG1$'/$2}
    # Not the proxy of this machine, that Podman gives to the containers
    output=$(podman exec -e https_proxy= -e HTTPS_PROXY= lab-poller sh -c "$line ${4:-}") \
        || code=$?
    echo "$1: $code, $output"
    if [[ -z $line || $code != "$3" ]]; then
        echo "$1 ended with the code $code instead of $3." >&2
        return 1
    fi
}
trusted="--ca-cert /tmp/lab-https.pem"
check_https check_https / 0
check_https check_https_certificate 30,14 0
check_https check_https_verified / 2
check_https check_https_certificate_verified 30,14 2
check_https check_https_verified / 0 "$trusted"
check_https check_https_certificate_verified 30,14 0 "$trusted"
check_https check_https_certificate_verified 400,14 1 "$trusted"

echo "--- reload with a broken configuration ---"
cat >"$CONFIG_DIR/hosts/broken.cfg" <<'EOF'
define host {
    use                 no-such-template
    host_name           broken-host
    check_command       no-such-command
}
EOF
send_command RELOAD_CONFIG
# Time enough for the check and for a wrong restart to show
sleep 20
arbiter_log=$(podman logs lab-arbiter 2>&1)
if [[ $(arbiter_restarts) != 0 ]]; then
    echo "The arbiter restarted with a broken configuration." >&2
    exit 1
fi
if ! grep -q 'the arbiter keeps the current one' <<<"$arbiter_log" \
        || ! grep -q 'ERROR.*/etc/shinken/hosts/broken.cfg' <<<"$arbiter_log"; then
    echo "The arbiter does not log why the reload was refused." >&2
    exit 1
fi

echo "--- reload with a valid configuration ---"
rm "$CONFIG_DIR/hosts/broken.cfg"
send_command RELOAD_CONFIG
wait_until_arbiter_restarts
wait_until_ready
if [[ $(arbiter_restarts) != 1 ]]; then
    echo "The arbiter restarted $(arbiter_restarts) times instead of once." >&2
    exit 1
fi

echo "--- clean stop ---"
for role in arbiter receiver broker reactionner poller scheduler; do
    podman stop "lab-$role" >/dev/null
    code=$(podman inspect -f '{{.State.ExitCode}}' "lab-$role")
    if [[ $code != 0 ]]; then
        echo "lab-$role stopped with the exit code $code." >&2
        exit 1
    fi
done
echo "Reload and stop succeeded."
