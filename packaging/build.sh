#!/bin/bash
# Build the packages of a distribution in a clean container of this distribution.
#
# Usage: packaging/build.sh IMAGE DIRECTORY
#   packaging/build.sh docker.io/library/debian:13 dist/debian13
#   packaging/build.sh docker.io/library/almalinux:10 dist/el10
#
# The packages are for the version of the image only: their libraries are the
# ones of its Python. The sources are the last commit, without the local changes.
#
#   REVISION      another commit or tag to build
#   PODMAN        the command, podman by default
#   PODMAN_ARGS   more options for "podman run", as a proxy: --network host -e https_proxy
set -euo pipefail

(( $# == 2 )) || { sed -n '2,/^set -e/{/^set/!s/^# \{0,1\}//p;}' "$0" >&2; exit 2; }
image=$1
mkdir -p "$2"
output=$(cd "$2" && pwd)
cd "$(dirname "${BASH_SOURCE[0]}")/.."
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)

# Used in the container
# shellcheck disable=SC2016
build='
cd /tmp
cat >sources.tar.gz
if [ -e /etc/debian_version ]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends dpkg-dev >/dev/null
    tar xzf sources.tar.gz
    cd shinken-*
    apt-get build-dep -y -qq --no-install-recommends ./ >/dev/null
    dpkg-buildpackage -us -uc -b
    cp ../*.deb /output/
else
    mkdir -p rpmbuild/SOURCES
    mv sources.tar.gz "rpmbuild/SOURCES/shinken-$VERSION.tar.gz"
    tar xzf rpmbuild/SOURCES/*.tar.gz --strip-components=3 --wildcards \
        "*/packaging/rpm/shinken.spec"
    # An image that already has the tools does not need the repositories
    if ! command -v rpmbuild >/dev/null; then
        dnf install -y -q rpm-build "dnf-command(builddep)"
        dnf builddep -y -q shinken.spec
    fi
    rpmbuild -bb --define "_topdir $PWD/rpmbuild" shinken.spec
    cp rpmbuild/RPMS/*/*.rpm /output/
fi'
read -ra podman <<<"${PODMAN:-podman} run --rm -i ${PODMAN_ARGS:-}"
git archive --format=tar.gz --prefix="shinken-$version/" "${REVISION:-HEAD}" |
    "${podman[@]}" -e VERSION="$version" -v "$output:/output:z" "$image" bash -euc "$build"
ls "$output"
