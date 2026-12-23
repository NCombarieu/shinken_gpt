#!/bin/bash
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
IMAGE=${SHINKEN_LAB_IMAGE:-localhost/shinken:integration}
NETWORK=${SHINKEN_LAB_NETWORK:-shinken-integration}
CONFIG_DIR=$(mktemp -d)
STATE_DIR=$(mktemp -d)
CONTAINERS=(lab-arbiter lab-scheduler lab-poller lab-reactionner lab-broker lab-receiver lab-http)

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
        # them with the user of the image. Not the shared secret.
        podman run --rm -v "$STATE_DIR:/state:ro,z" "$IMAGE" \
            find /state -type f ! -name '*shared_secret*' -printf '--- %P ---\n' \
            -exec cat {} ';' >&2 || true
    fi
    for container in "${CONTAINERS[@]}"; do
        podman rm -f "$container" >/dev/null 2>&1 || true
    done
    podman network rm "$NETWORK" >/dev/null 2>&1 || true
    rm -rf "$CONFIG_DIR" "$STATE_DIR"
    exit "$status"
}
trap cleanup EXIT

cp -a "$ROOT_DIR/etc/." "$CONFIG_DIR/"

# Addresses, modules_dir and the status web UI are adapted by the image
# entrypoint itself (SHINKEN_CONTAINER_DNS=1, SHINKEN_STATUS_WEBUI=1), exactly
# as in compose.yaml: only test-specific settings are changed here.
sed -i -E 's/^max_service_check_spread=.*/max_service_check_spread=0/' "$CONFIG_DIR/shinken.cfg"
sed -i -E 's/^max_host_check_spread=.*/max_host_check_spread=0/' "$CONFIG_DIR/shinken.cfg"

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
podman build --format docker --tag "$IMAGE" --file Containerfile .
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
    --cap-drop ALL
    -e SHINKEN_CONTAINER_DNS=1
    -e SHINKEN_STATUS_WEBUI=1
    -e TZ=Europe/Paris
    -v "$CONFIG_DIR:/etc/shinken:ro,Z"
    -v "$ROOT_DIR/integration:/opt/shinken-integration:ro,Z"
    -v "$STATE_DIR/data:/var/lib/shinken:z"
)

run_daemon() {
    local role=$1
    shift
    podman run -d --name "lab-$role" --network-alias "$role" \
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

deadline=$((SECONDS + 120))
while (( SECONDS < deadline )); do
    all_running=1
    for container in lab-arbiter lab-scheduler lab-poller lab-reactionner lab-broker lab-receiver lab-http; do
        if [[ $(podman inspect -f '{{.State.Running}}' "$container" 2>/dev/null || true) != true ]]; then
            all_running=0
            break
        fi
    done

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
    grep -q 'integration-http' <<<"$livestatus" || pending+=" livestatus-report"
    grep -q '^host-ok lab-http ' <<<"$markers" || pending+=" marker:host-ok-lab-http"
    grep -q '^host-ok broker ' <<<"$markers" || pending+=" marker:host-ok-broker"
    grep -q '^http-ok lab-http 200$' <<<"$markers" || pending+=" marker:http-ok"
    grep -q '^critical-seen lab-http$' <<<"$markers" || pending+=" marker:critical-seen"
    for expected in integration-http integration-broker 'HTTP endpoint' 'DNS resolution' 'Intentional critical'; do
        grep -q "$expected" <<<"$status_json" || pending+=" status:${expected// /_}"
    done
    grep -q '<title>Shinken Status</title>' <<<"$dashboard" || pending+=" dashboard-title"

    if [[ -z $pending ]]; then
        echo "Distributed Shinken integration and broker web UI succeeded."
        echo "$markers"
        echo "$status_json"
        podman ps --filter "network=${NETWORK}"
        exit 0
    fi
    sleep 2
done

echo "Integration checks and web status did not complete within 120 seconds." >&2
echo "Unmet conditions at the last round:${pending:- none recorded}" >&2
echo "--- livestatus report ---" >&2
echo "${livestatus:-empty}" >&2
echo "--- arbiter listening sockets (hex address:port, state 0A) ---" >&2
podman exec lab-arbiter sh -c 'grep " 0A " /proc/net/tcp /proc/net/tcp6' >&2 || true
exit 1
