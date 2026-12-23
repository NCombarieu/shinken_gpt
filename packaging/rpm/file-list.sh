#!/bin/bash
# Write the %files list of an rpm from debian/<package>.install, so that the two
# formats have the same content.
#
# Usage: packaging/rpm/file-list.sh BUILD_ROOT <debian/PACKAGE.install
set -euo pipefail

cd "$1"
while IFS= read -r path; do
    # The directory of the shared files has its owner in the spec file
    case "$path" in etc/shinken/certs|var/*) continue ;; esac
    [[ -e $path || -L $path ]] || { echo "$0: no $path in $1" >&2; exit 1; }
    find "$path" -type d -printf '%%dir "/%p"\n' \
        -o -path 'etc/*' -printf '%%config(noreplace) "/%p"\n' \
        -o -printf '"/%p"\n'
done
