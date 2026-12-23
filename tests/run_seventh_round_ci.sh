#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$ROOT/sunshinecloud-seventh-round.sh"
CI_ROOT="$(mktemp -d /tmp/sunshinecloud-seventh-ci.XXXXXX)"
APT_LOG="$CI_ROOT/apt-get.log"
SUCCESS_LOG="$CI_ROOT/acceptance.log"
FAILURE_LOG="$CI_ROOT/failure.log"
MANIFEST_FILE="$CI_ROOT/preserved-files.sha256"

if [[ ! -e /.dockerenv && ! -e /run/.containerenv ]]; then
  echo "Refusing to run the destructive package integration test outside a container" >&2
  exit 2
fi
if [[ "${EUID}" -ne 0 ]]; then
  echo "The isolated package lifecycle test requires container root" >&2
  exit 2
fi

cleanup_ci() {
  local rc=$?
  if [[ -n "${CI_ROOT:-}" && "$CI_ROOT" == /tmp/sunshinecloud-seventh-ci.* ]]; then
    rm -rf -- "$CI_ROOT"
  fi
  exit "$rc"
}
trap cleanup_ci EXIT

export PATH="/usr/local/bin:$PATH"
printf '%s\n' "$CI_ROOT" >/run/sunshinecloud-seventh-ci-root

cat >/usr/sbin/policy-rc.d <<'POLICY'
#!/bin/sh
exit 101
POLICY
chmod 0755 /usr/sbin/policy-rc.d

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  adduser build-essential ca-certificates curl debhelper dh-python dpkg-dev git pybuild-plugin-pyproject \
  python3 python3-setuptools sudo supervisor

write_stub() {
  local path=$1
  install -d "$(dirname "$path")"
  cat >"$path"
  chmod 0755 "$path"
}

write_stub /usr/local/bin/sudo <<'STUB'
#!/bin/sh
if [ "${1:-}" = "-v" ]; then
  exit 0
fi
exec "$@"
STUB

write_stub /usr/local/bin/apt-get <<'STUB'
#!/bin/sh
ci_root=$(cat /run/sunshinecloud-seventh-ci-root)
printf '%s\n' "$*" >>"$ci_root/apt-get.log"
exec /usr/bin/apt-get "$@"
STUB

write_stub /usr/local/bin/systemctl <<'STUB'
#!/bin/sh
if [ "$1" = "is-active" ] && [ "${3:-}" = "supervisor" ]; then
  exit 0
fi
exit 1
STUB

write_stub /usr/local/bin/supervisorctl <<'STUB'
#!/bin/sh
while [ "$#" -gt 0 ]; do
  case "$1" in
    -c) shift 2 ;;
    *) break ;;
  esac
done
command=${1:-}
target=${2:-}
ci_root=$(cat /run/sunshinecloud-seventh-ci-root)
state="$ci_root/supervisor-target-running"
case "$command:$target" in
  pid:)
    printf '4242\n'
    ;;
  reread:)
    printf 'No config updates to processes\n'
    ;;
  update:sunshinecloud-automatic1111)
    : >"$state"
    printf 'sunshinecloud-automatic1111: updated\n'
    ;;
  update:)
    printf 'No config updates to processes\n'
    ;;
  status:)
    printf 'legacy-worker RUNNING pid 812 uptime 1 day\n'
    if [ -f "$state" ]; then
      printf 'sunshinecloud-automatic1111 RUNNING pid 913 uptime 1 second\n'
    else
      printf 'sunshinecloud-automatic1111 STOPPED Not started\n'
    fi
    ;;
  status:sunshinecloud-automatic1111)
    if [ -f "$state" ]; then
      printf 'sunshinecloud-automatic1111 RUNNING pid 913 uptime 1 second\n'
    else
      printf 'sunshinecloud-automatic1111 STOPPED Not started\n'
    fi
    ;;
  stop:sunshinecloud-automatic1111)
    rm -f "$state"
    ;;
  *)
    printf 'unexpected supervisorctl call: %s %s\n' "$command" "$target" >&2
    exit 2
    ;;
esac
STUB
install -m 0755 /usr/local/bin/supervisorctl /usr/bin/supervisorctl

write_stub /usr/local/bin/curl <<'STUB'
#!/bin/sh
output=""
url=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o) output=$2; shift 2 ;;
    http://*|https://*) url=$1; shift ;;
    *) shift ;;
  esac
done
if [ -n "$output" ]; then
  printf 'isolated HTTP response for %s\n' "$url" >"$output"
fi
printf 'simulated curl success: %s\n' "$url"
STUB

write_stub /usr/local/bin/git <<'STUB'
#!/bin/sh
if [ "${FAIL_GIT_CLONE:-0}" = "1" ] && [ "${1:-}" = "clone" ]; then
  echo "injected isolated clone failure" >&2
  exit 42
fi
if [ "${1:-}" = "-C" ] &&
  [ "$2" = "/apps/automatic1111/repositories/stable-diffusion-stability-ai" ] &&
  [ "${3:-}" = "rev-parse" ] && [ "${4:-}" = "HEAD" ]; then
  printf '%s\n' "cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf"
  exit 0
fi
exec /usr/bin/git "$@"
STUB

write_stub /usr/local/bin/sunshinecloud-admin <<'STUB'
#!/bin/sh
ci_root=$(cat /run/sunshinecloud-seventh-ci-root)
printf 'admin %s\n' "$*" >>"$ci_root/commands.log"
[ "$1" = "install" ] && [ "$2" = "automatic1111" ] &&
  [ "$3" = "--backend" ] && [ "$4" = "cpu" ] || exit 2
mkdir -p \
  /apps/automatic1111/repositories/stable-diffusion-stability-ai/.git \
  /opt/sunshinecloud/runtimes/environments/automatic1111/bin \
  /etc/supervisor/conf.d
if [ ! -e /apps/automatic1111/source-ci-marker ]; then
  printf 'source fixture\n' >/apps/automatic1111/source-ci-marker
fi
cat >/opt/sunshinecloud/runtimes/environments/automatic1111/bin/python <<'PYTHON'
#!/bin/sh
cat >/dev/null
printf 'Python: 3.10.18 (CI simulation)\n'
printf 'torch: 2.7.1+cpu (CI simulation)\n'
printf 'torchvision: 0.22.1+cpu (CI simulation)\n'
printf 'clip: imported (CI simulation)\n'
printf 'CUDA available: False\n'
PYTHON
chmod 0755 /opt/sunshinecloud/runtimes/environments/automatic1111/bin/python
cat >/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf <<'CONF'
[program:sunshinecloud-automatic1111]
command=/usr/bin/sunshinecloud-internal-run automatic1111
user=sdwebui
CONF
STUB

write_stub /usr/local/bin/sunshinecloud-version <<'STUB'
#!/bin/sh
printf 'SunshineCloud 0.1.0-1 (CI simulation)\n'
STUB

write_stub /usr/local/bin/sunshinecloud-doctor <<'STUB'
#!/bin/sh
printf 'doctor (CI simulation)\n'
STUB

write_stub /usr/local/bin/sunshinecloud-status <<'STUB'
#!/bin/sh
printf 'status %s (CI simulation)\n' "$*"
STUB

write_stub /usr/local/bin/sunshinecloud-start <<'STUB'
#!/bin/sh
[ "$1" = "automatic1111" ] || exit 2
ci_root=$(cat /run/sunshinecloud-seventh-ci-root)
: >"$ci_root/supervisor-target-running"
printf 'start %s (CI simulation)\n' "$1"
STUB

write_stub /opt/sunshinecloud/bin/micromamba <<'STUB'
#!/bin/sh
case "${1:-}" in
  --version) echo '2.10.0 (CI fixture)' ;;
  env) echo 'Name  Active  Path'; echo 'base  *  /opt/sunshinecloud/runtimes/base' ;;
  *) exit 2 ;;
esac
STUB

write_stub /opt/sunshinecloud/bin/uv <<'STUB'
#!/bin/sh
case "${1:-}:${2:-}" in
  --version:) echo 'uv 0.14.0 (CI fixture)' ;;
  pip:check) echo 'No broken requirements found (CI simulation)' ;;
  *) exit 2 ;;
esac
STUB

mkdir -p "$CI_ROOT/caddy/DEBIAN"
cat >"$CI_ROOT/caddy/DEBIAN/control" <<'CONTROL'
Package: sunshinecloud-caddy
Version: 0.0.1
Architecture: all
Maintainer: CI fixture <ci@example.invalid>
Description: Isolated dummy alternative for Caddy
CONTROL
dpkg-deb --build "$CI_ROOT/caddy" "$CI_ROOT/sunshinecloud-caddy.deb"
dpkg -i "$CI_ROOT/sunshinecloud-caddy.deb"

TARGET_COMMIT="98e5859f5817d0a738af5144e275fe74c7b84115"
git -c safe.directory="$ROOT" -C "$ROOT" fetch --depth 1 origin "$TARGET_COMMIT"
SEED_SOURCE="$CI_ROOT/seed-source"
mkdir -p "$SEED_SOURCE"
git -c safe.directory="$ROOT" -C "$ROOT" archive "$TARGET_COMMIT" |
  tar -x -C "$SEED_SOURCE"
(
  cd "$SEED_SOURCE"
  DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -us -uc -b
)
PACKAGE_VERSION="$(dpkg-parsechangelog -l "$SEED_SOURCE/debian/changelog" -S Version)"
SEED_DEB="$(find "$CI_ROOT" -maxdepth 2 -type f \
  -name "sunshinecloud-core_${PACKAGE_VERSION}_amd64.deb" -print -quit)"
[[ -n "$SEED_DEB" ]] || {
  echo "Could not locate the same-version seed package" >&2
  exit 1
}
dpkg -i "$SEED_DEB"
[[ "$(dpkg-query -W -f='${db:Status-Status}' sunshinecloud-core)" == "installed" ]]
[[ "$(dpkg-query -W -f='${Version}' sunshinecloud-core)" == "$PACKAGE_VERSION" ]]

mkdir -p \
  /opt/sunshinecloud/runtimes/base \
  /opt/sunshinecloud/runtimes/python \
  /opt/sunshinecloud/runtimes/environments/automatic1111 \
  /apps/automatic1111/models \
  /apps/automatic1111/outputs \
  /apps/automatic1111/config \
  /var/lib/sunshinecloud/automatic1111 \
  /var/lib/sunshinecloud/apps \
  /etc/sunshinecloud
printf 'runtime-base\n' >/opt/sunshinecloud/runtimes/base/ci-marker
printf 'runtime-python\n' >/opt/sunshinecloud/runtimes/python/ci-marker
printf 'environment-must-survive\n' \
  >/opt/sunshinecloud/runtimes/environments/automatic1111/ci-marker
printf 'model-data-must-survive\n' >/apps/automatic1111/models/ci-model.safetensors
printf 'output-must-survive\n' >/apps/automatic1111/outputs/ci-output.png
printf 'config-must-survive\n' >/apps/automatic1111/config/ci-config.json
printf 'user-state-must-survive\n' >/var/lib/sunshinecloud/automatic1111/ci-state.json
printf 'install-record-must-survive\n' >/var/lib/sunshinecloud/apps/ci-record.json
printf 'system-config-must-survive\n' >/etc/sunshinecloud/ci-protected.conf
find \
  /opt/sunshinecloud/bin/micromamba \
  /opt/sunshinecloud/bin/uv \
  /opt/sunshinecloud/runtimes \
  /apps/automatic1111 \
  /var/lib/sunshinecloud \
  /etc/sunshinecloud \
  -type f -print0 | sort -z | xargs -0 sha256sum >"$MANIFEST_FILE"

echo "Running expected-failure check for clone diagnostics and temp cleanup"
set +e
FAIL_GIT_CLONE=1 LOG_FILE="$FAILURE_LOG" bash "$SCRIPT"
failure_status=$?
set -e
[[ "$failure_status" -ne 0 ]] || {
  echo "Injected clone failure unexpectedly succeeded" >&2
  exit 1
}
grep -q "验收失败" "$FAILURE_LOG"
grep -q "失败阶段：3/14" "$FAILURE_LOG"
! find /tmp -maxdepth 1 -type d -name 'sunshinecloud-seventh-round.*' -print -quit |
  grep -q .

echo "Running full isolated acceptance flow"
LOG_FILE="$SUCCESS_LOG" bash "$SCRIPT"

[[ "$(dpkg-query -W -f='${db:Status-Status}' sunshinecloud-core)" == "installed" ]]
[[ "$(dpkg-query -W -f='${Version}' sunshinecloud-core)" == "$PACKAGE_VERSION" ]]
remove_line="$(grep -nE '^remove -y sunshinecloud-core$' "$APT_LOG" | tail -n 1 | cut -d: -f1)"
install_line="$(grep -nE '^install -y /tmp/sunshinecloud-seventh-round\.[^ ]+/sunshinecloud-core_.*_amd64\.deb$' \
  "$APT_LOG" | tail -n 1 | cut -d: -f1 || true)"
[[ -n "$remove_line" ]] || {
  echo "APT log did not show removal of the same-version seed package" >&2
  cat "$APT_LOG" >&2
  exit 1
}
[[ -n "$install_line" && "$remove_line" -lt "$install_line" ]] || {
  echo "APT log did not show local .deb installation after remove" >&2
  cat "$APT_LOG" >&2
  exit 1
}
find \
  /opt/sunshinecloud/bin/micromamba \
  /opt/sunshinecloud/bin/uv \
  /opt/sunshinecloud/runtimes \
  /apps/automatic1111 \
  /var/lib/sunshinecloud \
  /etc/sunshinecloud \
  -type f -print0 | sort -z | xargs -0 sha256sum >"$CI_ROOT/preserved-files-after.sha256"
while read -r expected_hash expected_path; do
  [[ -f "$expected_path" ]] || {
    echo "Preserved file disappeared: $expected_path" >&2
    exit 1
  }
  actual_hash="$(sha256sum "$expected_path" | awk '{print $1}')"
  [[ "$actual_hash" == "$expected_hash" ]] || {
    echo "Preserved file changed: $expected_path" >&2
    exit 1
  }
done <"$MANIFEST_FILE"
! find /tmp -maxdepth 1 -type d -name 'sunshinecloud-seventh-round.*' -print -quit |
  grep -q .
grep -q "其他 Supervisor 程序组状态与验收前一致" "$SUCCESS_LOG"
grep -q "本轮实机验收核心流程完成" "$SUCCESS_LOG"
! grep -Eqi 'apt-get[[:space:]]+purge|curl[[:space:]]+[^[:cntrl:]]*-k|nvidia-driver|dkms|modprobe' \
  "$APT_LOG" "$SUCCESS_LOG"

echo "PASS: isolated Ubuntu package lifecycle and script assertions completed"
echo "The Supervisor, application install, PyTorch, and HTTP responses above were simulated."
