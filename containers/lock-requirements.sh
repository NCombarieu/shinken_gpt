#!/bin/sh
# Write the lock files used by the Containerfile: the exact version and the
# hashes of each Python dependency, for all platforms and Python 3.11 to 3.14.
#
#   containers/lock-requirements.sh              after a change of the dependencies in
#                                                pyproject.toml or requirements-build.in:
#                                                the versions still valid are kept
#   containers/lock-requirements.sh --upgrade    take the latest versions allowed
#
# Needs uv (https://docs.astral.sh/uv/) and access to the package index. The CI runs
# it and fails when it changes a file.
set -eu
cd "$(dirname "$0")/.."

lock() {
  output=$1
  shift
  uv pip compile --quiet --universal --python-version 3.11 --generate-hashes \
    --custom-compile-command containers/lock-requirements.sh --output-file "$output" "$@"
}

lock requirements.lock --extra livestatus "$@" pyproject.toml
lock requirements-build.lock "$@" requirements-build.in
