#!/usr/bin/env bash
# Official installer for supported Debian amd64 releases.
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=lib/install-common.sh
source "$SCRIPT_DIR/lib/install-common.sh"
sunshinecloud_install debian "12 13" "$@"
