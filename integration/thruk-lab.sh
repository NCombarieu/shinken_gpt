#!/bin/bash
# Runs the six daemons in containers, and a real Thruk with the example files of doc/thruk/.
# thruk_lab.py then uses Thruk as an administrator does: the pages, searches and exports,
# commands with their effect in Livestatus, a user who only sees his objects, and a reload.
#
# SHINKEN_LAB_IMAGE: tag of the image. It is built first, unless
# SHINKEN_LAB_BUILD=0 (image already there).
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
IMAGE=${SHINKEN_LAB_IMAGE:-localhost/shinken:integration}
# Thruk 3.30 (OMD 5.80), given by digest: the tags move
THRUK_IMAGE=docker.io/consol/omd-labs-debian@sha256:e140902ba2bc2ba042836c5137fefab56d4b70716aae5d21f51a2afaf6fcb73f
NAME=shinken-thruk-lab
ROLES=(scheduler poller reactionner broker receiver arbiter)
WORK_DIR=$(mktemp -d)

cleanup() {
    local status=$?
    if (( status != 0 )); then
        podman ps -a --filter "network=$NAME" >&2 || true
        for role in "${ROLES[@]}" thruk; do
            echo "--- $role logs ---" >&2
            podman logs --tail 60 "$NAME-$role" >&2 || true
        done
        echo "--- thruk.log ---" >&2
        podman exec "$NAME-thruk" tail -n 60 /omd/sites/demo/var/log/thruk.log >&2 || true
    fi
    for role in "${ROLES[@]}" thruk; do
        podman rm -f -v "$NAME-$role" >/dev/null 2>&1 || true
    done
    podman volume rm "$NAME-data" >/dev/null 2>&1 || true
    podman secret rm "$NAME" >/dev/null 2>&1 || true
    podman network rm "$NAME" >/dev/null 2>&1 || true
    rm -rf "$WORK_DIR"
    exit "$status"
}
trap cleanup EXIT

cd "$ROOT_DIR"
cp -a etc "$WORK_DIR/etc"
sed -i -E 's/^(max_(service|host)_check_spread)=.*/\1=0/' "$WORK_DIR/etc/shinken.cfg"
cp integration/thruk_lab.cfg "$WORK_DIR/etc/hosts/thruk-lab.cfg"

# The files that doc/thruk/ gives to the administrator: a block of a page, from its first line
example() { sed -n "/^$2/,/^\`\`\`/{/^\`\`\`/!p}" "doc/thruk/$1"; }
example 01-conteneur.md '- hosts: all' >"$WORK_DIR/playbook.yml"
example 02-connexion-livestatus.md '# Les dates affichées' >"$WORK_DIR/shinken.conf"
grep -q set_admin_password "$WORK_DIR/playbook.yml"
grep -q broker:50000 "$WORK_DIR/shinken.conf"

if [[ ${SHINKEN_LAB_BUILD:-1} != 0 ]]; then
    podman build --format docker --tag "$IMAGE" --file Containerfile .
fi
podman pull -q "$THRUK_IMAGE"
podman network create "$NAME" >/dev/null
podman volume create "$NAME-data" >/dev/null
# With what a shell could change: the example must give Thruk exactly this password
# shellcheck disable=SC2016
password=$(python3 -c 'import secrets; print(secrets.token_hex(16))')'$HOME"`id`\ x'
printf '%s' "$password" | podman secret create "$NAME" - >/dev/null

# As doc/thruk/01-conteneur.md, but on another port
podman run -d --name "$NAME-thruk" --network "$NAME" -p 127.0.0.1:18443:443 \
    --secret "$NAME,target=thruk_admin" \
    -v "$WORK_DIR/shinken.conf:/omd/sites/demo/etc/thruk/thruk_local.d/shinken.conf:ro,Z" \
    -v "$WORK_DIR/playbook.yml:/root/ansible_dropin/playbook.yml:ro,Z" \
    "$THRUK_IMAGE" >/dev/null

for role in "${ROLES[@]}"; do
    options=()
    [[ $role != broker ]] || options=(-p 127.0.0.1:15001:50000)
    podman run -d --name "$NAME-$role" --network "$NAME" --network-alias "$role" \
        --restart always --security-opt no-new-privileges --cap-drop ALL --read-only \
        --tmpfs /tmp:mode=1777 --tmpfs /run/shinken:mode=1777 --tmpfs /var/log/shinken:mode=1777 \
        -e SHINKEN_CONTAINER_DNS=1 -e TZ=Europe/Paris \
        -v "$WORK_DIR/etc:/etc/shinken:ro,z" -v "$NAME-data:/var/lib/shinken:z" \
        "${options[@]}" "$IMAGE" "$role" >/dev/null
done

THRUK_PASSWORD=$password python3 integration/thruk_lab.py "$NAME" "$WORK_DIR"
