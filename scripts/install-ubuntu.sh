#!/usr/bin/env bash
# Official installer for supported Ubuntu amd64 releases.
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# shellcheck source=lib/install-common.sh
source "$SCRIPT_DIR/lib/install-common.sh"
sunshinecloud_install ubuntu "24.04 26.04" "$@"
