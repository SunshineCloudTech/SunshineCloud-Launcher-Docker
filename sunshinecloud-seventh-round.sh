#!/usr/bin/env bash
# SunshineCloud Launcher 第七轮实机验收
# Target: Ubuntu 26.04.1 LTS / WSL2 / amd64
# Commit: resolved from TARGET_COMMIT or the checked-out HEAD
#
# 重要安全约束：
# - 先 remove 旧 sunshinecloud-core，再安装本轮构建的新 .deb；绝不 purge。
# - 不删除、不重建 micromamba、uv、Runtime、Python 环境、模型、输出或用户配置。
# - 不安装、更新、卸载或修改 NVIDIA 驱动、DKMS、内核模块。
# - 不下载模型或第三方扩展。
# - 不使用 curl -k，不关闭 TLS 校验。
#
# Usage:
#   chmod +x sunshinecloud-seventh-round.sh
#   ./sunshinecloud-seventh-round.sh
set -Eeuo pipefail
IFS=$'\n\t'
umask 077

REPO_URL="https://github.com/SunshineCloudTech/SunshineCloud-Launcher-Docker.git"
TARGET_COMMIT="${TARGET_COMMIT:-$(git rev-parse HEAD)}"
[[ "$TARGET_COMMIT" =~ ^[0-9a-f]{40}$ ]] || { printf "Invalid TARGET_COMMIT: %s\n" "$TARGET_COMMIT" >&2; exit 2; }
PACKAGE_NAME="sunshinecloud-core"
APP_ID="automatic1111"
APP_PORT="7860"
PYTORCH_CPU_INDEX="https://download.pytorch.org/whl/cpu/"
PYTORCH_R2_INDEX="https://download-r2.pytorch.org/whl/cpu/"
BUILD_DEPS=(
  build-essential git ca-certificates curl dpkg-dev debhelper dh-python
  pybuild-plugin-pyproject python3 python3-setuptools
)

TIMESTAMP="$(date '+%Y%m%d-%H%M%S')"
LOG_FILE="${LOG_FILE:-/var/tmp/sunshinecloud-seventh-round-${TIMESTAMP}.log}"
PACKAGE_ARTIFACT_DIR="${PACKAGE_ARTIFACT_DIR:-}"
WORK_DIR=""
PHASE="初始化"
FAILED_COMMAND=""
STARTED_AT="$(date +%s)"
MODEL_WATCH_PID=""
MODEL_WATCH_STOP=""

mkdir -p "$(dirname "$LOG_FILE")"
touch "$LOG_FILE"
chmod 0600 "$LOG_FILE"
exec > >(tee -a "$LOG_FILE") 2>&1

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

phase() {
  PHASE="$1"
  log "===== ${PHASE} ====="
}

die() {
  log "FATAL: $*"
  exit 1
}

run() {
  printf '+'
  printf ' %q' "$@"
  printf '\n'
  "$@"
}

capture_other_supervisor_programs() {
  local destination=$1
  local raw_output=$2
  if ! sudo supervisorctl -c /etc/supervisor/supervisord.conf status 2>&1 |
    tee "$raw_output" >/dev/null; then
    cat "$raw_output"
    die "无法读取 Supervisor 程序组状态，拒绝继续"
  fi
  awk '$1 != "sunshinecloud-automatic1111"' "$raw_output" |
    awk '{print $1, $2, $3, $4}' |
    sort >"$destination"
}

cleanup() {
  local rc=$?
  if [[ -n "${MODEL_WATCH_PID:-}" ]] && kill -0 "$MODEL_WATCH_PID" 2>/dev/null; then
    : >"${MODEL_WATCH_STOP:-$WORK_DIR/model-watch-stop}"
    wait "$MODEL_WATCH_PID" || true
  fi
  if [[ -n "${WORK_DIR:-}" && -d "$WORK_DIR" ]]; then
    rm -rf -- "$WORK_DIR"
  fi
  local ended
  ended="$(date +%s)"
  log "结束状态：$rc；阶段：$PHASE；耗时：$((ended - STARTED_AT)) 秒"
  log "日志文件：$LOG_FILE"
  return "$rc"
}

on_error() {
  local rc=$?
  FAILED_COMMAND="${BASH_COMMAND:-unknown}"
  log "验收失败：exit=$rc"
  log "失败阶段：$PHASE"
  log "失败命令：$FAILED_COMMAND"
  exit "$rc"
}

trap on_error ERR
trap cleanup EXIT

command -v sudo >/dev/null || die "缺少 sudo"
sudo -v

phase "1/14 系统环境检查"
[[ -r /etc/os-release ]] || die "无法读取 /etc/os-release"
# shellcheck disable=SC1091
source /etc/os-release
log "系统：${PRETTY_NAME:-unknown}"
log "架构：$(dpkg --print-architecture)"
log "内核：$(uname -r)"
[[ "${ID:-}" == "ubuntu" ]] || die "本脚本目标为 Ubuntu"
[[ "$(dpkg --print-architecture)" == "amd64" ]] || die "仅支持 amd64"
grep -qiE 'microsoft|WSL' /proc/sys/kernel/osrelease ||
  log "WARNING: 未检测到典型 WSL 内核标识，继续执行通用 Ubuntu 检查"
[[ "${VERSION_ID:-}" == "26.04" ]] ||
  log "WARNING: 当前 Ubuntu 版本为 ${VERSION_ID:-unknown}，目标验收版本为 26.04"
log "当前用户：$(id -un)"
log "日志：$LOG_FILE"
log "验收源码 Commit：$TARGET_COMMIT"

phase "2/14 安装构建依赖"
run sudo apt-get -o Acquire::http::Timeout=30 \
  -o Acquire::https::Timeout=30 -o Acquire::Retries=2 update
run sudo apt-get -o Acquire::http::Timeout=30 \
  -o Acquire::https::Timeout=30 -o Acquire::Retries=2 \
  install -y "${BUILD_DEPS[@]}"

phase "3/14 创建隔离工作目录并检出固定 Commit"
WORK_DIR="$(mktemp -d /tmp/sunshinecloud-seventh-round.XXXXXX)"
SOURCE_DIR="$WORK_DIR/source"
run git clone --no-checkout "$REPO_URL" "$SOURCE_DIR"
run git -C "$SOURCE_DIR" fetch --depth 1 origin "$TARGET_COMMIT"
run git -C "$SOURCE_DIR" checkout --detach "$TARGET_COMMIT"
ACTUAL_COMMIT="$(git -C "$SOURCE_DIR" rev-parse HEAD)"
[[ "$ACTUAL_COMMIT" == "$TARGET_COMMIT" ]] || die "检出 Commit 不匹配"
[[ -z "$(git -C "$SOURCE_DIR" status --porcelain)" ]] || die "源码工作区不干净"
log "固定 Commit：$ACTUAL_COMMIT"

TARGET_MANIFEST="$SOURCE_DIR/src/sunshinecloud/manifests/automatic1111.json"
python3 - "$TARGET_MANIFEST" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as manifest_file:
    manifest = json.load(manifest_file)
if "--no-download-sd-model" not in manifest["launch"]["command"]:
    raise SystemExit(
        "refusing deployment: pinned AUTOMATIC1111 manifest may download a model at startup"
    )
PY
grep -Fq '("config_states", True)' "$SOURCE_DIR/src/sunshinecloud/permissions.py" ||
  die "固定 Commit 未将 A1111 config_states 放入持久化数据目录；服务启动会因权限失败"

phase "4/14 检查 Debian 构建依赖"
(
  cd "$SOURCE_DIR"
  run dpkg-checkbuilddeps
)

phase "5/14 构建 Debian 软件包"
(
  cd "$SOURCE_DIR"
  run dpkg-buildpackage -us -uc -b
)
mapfile -t DEB_FILES < <(
  find "$WORK_DIR" -maxdepth 2 -type f \
    -name 'sunshinecloud-core_*_amd64.deb' -print | sort
)
[[ "${#DEB_FILES[@]}" -eq 1 ]] || {
  printf '找到的 deb 文件：\n%s\n' "${DEB_FILES[*]:-无}"
  die "期望恰好构建一个 sunshinecloud-core amd64 .deb"
}
DEB_FILE="${DEB_FILES[0]}"
DEB_PACKAGE="$(dpkg-deb -f "$DEB_FILE" Package)"
DEB_VERSION="$(dpkg-deb -f "$DEB_FILE" Version)"
DEB_ARCH="$(dpkg-deb -f "$DEB_FILE" Architecture)"
[[ "$DEB_PACKAGE" == "$PACKAGE_NAME" ]] || die "包名异常：$DEB_PACKAGE"
[[ "$DEB_ARCH" == "amd64" ]] || die "包架构异常：$DEB_ARCH"
log "构建包：$DEB_FILE"
log "包版本：$DEB_VERSION；架构：$DEB_ARCH"
sha256sum "$DEB_FILE"
if [[ -n "$PACKAGE_ARTIFACT_DIR" ]]; then
  mkdir -p "$PACKAGE_ARTIFACT_DIR"
  cp -- "$DEB_FILE" "$PACKAGE_ARTIFACT_DIR/"
  log "保留构建包 Artifact：$PACKAGE_ARTIFACT_DIR/$(basename "$DEB_FILE")"
fi
run dpkg-deb --contents "$DEB_FILE"

phase "5.1/14 卸载旧包前验证新 .deb 内置 Runtime 工具"
PACKAGE_PAYLOAD_DIR="$WORK_DIR/package-payload"
mkdir -p "$PACKAGE_PAYLOAD_DIR"
run dpkg-deb --extract "$DEB_FILE" "$PACKAGE_PAYLOAD_DIR"
sudo python3 - "$PACKAGE_PAYLOAD_DIR" <<'PY'
import hashlib
import json
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(sys.argv[1]) / "usr/lib/sunshinecloud/runtime-tools"
manifest_path = root / "manifest.json"
if not manifest_path.is_file():
    raise SystemExit(f"Debian package is missing Runtime manifest: {manifest_path}")
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
if manifest.get("schema_version") != 1 or manifest.get("architecture") != "amd64":
    raise SystemExit("unsupported Debian package Runtime manifest")

for name in ("micromamba", "uv"):
    expected = manifest["tools"][name]
    binary = root / name
    if binary.is_symlink() or not binary.is_file() or not binary.stat().st_mode & 0o111:
        raise SystemExit(f"Debian package has a missing or non-executable {name}")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    if digest != expected["binary_sha256"]:
        raise SystemExit(f"Debian package {name} SHA256 mismatch")
    output = subprocess.run(
        [str(binary), "--version"],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
    ).stdout.strip()
    match = re.match(r"^(?:uv\\s+)?(\\d+\\.\\d+\\.\\d+)(?:\\s|$)", output)
    version = match.group(1) if match else ""
    if version != expected["version"]:
        raise SystemExit(f"Debian package {name} version mismatch: {output}")
    print(f"package {name}: {output} SHA256={digest}")
PY

phase "6/14 审查新包维护脚本与数据保护边界"
CONTROL_DIR="$WORK_DIR/deb-control"
mkdir -p "$CONTROL_DIR"
run dpkg-deb --control "$DEB_FILE" "$CONTROL_DIR"
for maintainer_script in preinst postinst prerm postrm; do
  if [[ -f "$CONTROL_DIR/$maintainer_script" ]]; then
    log "--- $maintainer_script ---"
    sed -n '1,240p' "$CONTROL_DIR/$maintainer_script"
  fi
done

# 防止 remove/purge 脚本删除用户 Runtime、应用环境或数据。
if grep -RniE \
  'rm[[:space:]].*(/opt/sunshinecloud|/apps|/var/lib/sunshinecloud)' \
  "$CONTROL_DIR"; then
  die "Debian maintainer script 存在删除 Runtime/应用/用户数据目录的高风险命令；中止卸载"
fi
# 此脚本只执行 remove，绝不执行 purge。
log "维护脚本未发现直接递归删除核心 Runtime/应用数据目录的命令"

phase "7/14 卸载前记录现有 Runtime、应用数据和 Supervisor 状态"
MAMBA_BIN="/opt/sunshinecloud/bin/micromamba"
UV_BIN="/opt/sunshinecloud/bin/uv"
MAMBA_BEFORE=""
UV_BEFORE=""
MAMBA_SHA_BEFORE=""
UV_SHA_BEFORE=""

if [[ -x "$MAMBA_BIN" ]]; then
  MAMBA_BEFORE="$("$MAMBA_BIN" --version)"
  MAMBA_SHA_BEFORE="$(sha256sum "$MAMBA_BIN" | awk '{print $1}')"
  log "现有 micromamba：$MAMBA_BEFORE"
else
  log "WARNING: 未发现 $MAMBA_BIN"
fi
if [[ -x "$UV_BIN" ]]; then
  UV_BEFORE="$("$UV_BIN" --version)"
  UV_SHA_BEFORE="$(sha256sum "$UV_BIN" | awk '{print $1}')"
  log "现有 uv：$UV_BEFORE"
else
  log "WARNING: 未发现 $UV_BIN"
fi

if [[ -x "$MAMBA_BIN" ]]; then
  run "$MAMBA_BIN" env list
fi

PRESERVE_PATHS=(
  /opt/sunshinecloud/bin/micromamba
  /opt/sunshinecloud/bin/uv
  /opt/sunshinecloud/runtimes/base
  /opt/sunshinecloud/runtimes/python
  /opt/sunshinecloud/runtimes/environments
  /opt/sunshinecloud/runtimes/environments/automatic1111
  /apps/automatic1111
  /var/lib/sunshinecloud/automatic1111
  /var/lib/sunshinecloud/apps
  /etc/sunshinecloud
)
declare -A PRESERVE_EXISTED=()
for path in "${PRESERVE_PATHS[@]}"; do
  if sudo test -e "$path"; then
    PRESERVE_EXISTED["$path"]=1
    log "保护对象存在：$path"
  else
    PRESERVE_EXISTED["$path"]=0
    log "保护对象当前不存在：$path"
  fi
done

SUPERVISOR_WAS_ACTIVE=0
SUPERVISOR_PID_BEFORE=""
if sudo systemctl is-active --quiet supervisor; then
  SUPERVISOR_WAS_ACTIVE=1
  SUPERVISOR_PID_BEFORE="$(
    sudo supervisorctl -c /etc/supervisor/supervisord.conf pid 2>/dev/null || true
  )"
  log "Supervisor 正在运行，PID=${SUPERVISOR_PID_BEFORE:-unknown}"
else
  log "WARNING: Supervisor 当前未运行"
fi

SUPERVISOR_OTHER_BEFORE="$WORK_DIR/supervisor-other-before.txt"
if (( SUPERVISOR_WAS_ACTIVE )); then
  capture_other_supervisor_programs \
    "$SUPERVISOR_OTHER_BEFORE" "$WORK_DIR/supervisor-status-before.txt"
  SUPERVISOR_PREFLIGHT="$WORK_DIR/supervisor-reread-before.txt"
  if ! sudo supervisorctl -c /etc/supervisor/supervisord.conf reread 2>&1 |
    tee "$SUPERVISOR_PREFLIGHT" >/dev/null; then
    cat "$SUPERVISOR_PREFLIGHT"
    die "Supervisor preflight reread failed; refusing package removal"
  fi
  if ! grep -Fxq "No config updates to processes" "$SUPERVISOR_PREFLIGHT"; then
    cat "$SUPERVISOR_PREFLIGHT"
    die "Supervisor has unrelated pending configuration changes; refusing package removal"
  fi
  log "Supervisor preflight confirms no pending changes before package removal"
fi

INSTALLED_STATUS="$(
  dpkg-query -W -f='${db:Status-Status}' "$PACKAGE_NAME" 2>/dev/null || true
)"
if [[ "$INSTALLED_STATUS" == "installed" ]]; then
  OLD_VERSION="$(dpkg-query -W -f='${Version}' "$PACKAGE_NAME")"
  log "检测到旧包：$PACKAGE_NAME $OLD_VERSION"
else
  OLD_VERSION=""
  log "系统当前未安装 $PACKAGE_NAME，跳过旧包卸载"
fi

phase "8/14 remove 旧 sunshinecloud-core（不执行 purge）"
if [[ "$INSTALLED_STATUS" == "installed" ]]; then
  # remove 会执行包的 prerm/postrm remove；不会执行 postrm purge。
  run sudo apt-get remove -y "$PACKAGE_NAME"
  REMAINING_STATUS="$(
    dpkg-query -W -f='${db:Status-Status}' "$PACKAGE_NAME" 2>/dev/null || true
  )"
  [[ "$REMAINING_STATUS" != "installed" ]] || die "旧包仍处于 installed 状态"
else
  log "没有已安装的旧包，无需 remove"
fi

phase "9/14 验证 remove 未破坏 Runtime 和用户数据"
for path in "${PRESERVE_PATHS[@]}"; do
  if [[ "${PRESERVE_EXISTED[$path]}" == "1" ]]; then
    sudo test -e "$path" || die "remove 意外删除了原有保护对象：$path"
  fi
done

if [[ -n "$MAMBA_BEFORE" ]]; then
  [[ -x "$MAMBA_BIN" ]] || die "remove 后 micromamba 不存在或不可执行"
  MAMBA_AFTER="$("$MAMBA_BIN" --version)"
  MAMBA_SHA_AFTER="$(sha256sum "$MAMBA_BIN" | awk '{print $1}')"
  [[ "$MAMBA_AFTER" == "$MAMBA_BEFORE" ]] || die "micromamba 版本发生变化"
  [[ "$MAMBA_SHA_AFTER" == "$MAMBA_SHA_BEFORE" ]] || die "micromamba 文件内容发生变化"
fi
if [[ -n "$UV_BEFORE" ]]; then
  [[ -x "$UV_BIN" ]] || die "remove 后 uv 不存在或不可执行"
  UV_AFTER="$("$UV_BIN" --version)"
  UV_SHA_AFTER="$(sha256sum "$UV_BIN" | awk '{print $1}')"
  [[ "$UV_AFTER" == "$UV_BEFORE" ]] || die "uv 版本发生变化"
  [[ "$UV_SHA_AFTER" == "$UV_SHA_BEFORE" ]] || die "uv 文件内容发生变化"
fi

if (( SUPERVISOR_WAS_ACTIVE )); then
  sudo systemctl is-active --quiet supervisor || die "remove 意外停止了系统 Supervisor"
  SUPERVISOR_PID_AFTER="$(
    sudo supervisorctl -c /etc/supervisor/supervisord.conf pid
  )"
  [[ "$SUPERVISOR_PID_AFTER" == "$SUPERVISOR_PID_BEFORE" ]] ||
    die "系统 Supervisor PID 发生变化：$SUPERVISOR_PID_BEFORE -> $SUPERVISOR_PID_AFTER"
  log "系统 Supervisor 仍在运行，PID 未变化"
fi

phase "10/14 安装本轮构建的新 .deb"
run sudo apt-get install -y "$DEB_FILE"
INSTALLED_VERSION="$(dpkg-query -W -f='${Version}' "$PACKAGE_NAME")"
[[ "$INSTALLED_VERSION" == "$DEB_VERSION" ]] ||
  die "安装版本不匹配：期望 $DEB_VERSION，实际 $INSTALLED_VERSION"
run sudo dpkg -V "$PACKAGE_NAME"
run sunshinecloud-version

if (( SUPERVISOR_WAS_ACTIVE )); then
  sudo systemctl is-active --quiet supervisor || die "安装核心包后系统 Supervisor 未运行"
  SUPERVISOR_PID_AFTER_INSTALL="$(
    sudo supervisorctl -c /etc/supervisor/supervisord.conf pid
  )"
  [[ "$SUPERVISOR_PID_AFTER_INSTALL" == "$SUPERVISOR_PID_BEFORE" ]] ||
    die "安装核心包后系统 Supervisor PID 发生变化"
fi

# 再次确认 Runtime 和数据目录没有被安装过程替换或删除。
for path in "${PRESERVE_PATHS[@]}"; do
  if [[ "${PRESERVE_EXISTED[$path]}" == "1" ]]; then
    sudo test -e "$path" || die "安装过程意外删除了原有保护对象：$path"
  fi
done

phase "10.1/14 验证 Debian 包内置 Runtime 工具及安装副本"
sudo test -x /usr/lib/sunshinecloud/runtime-tools/micromamba ||
  die "Debian 包缺少内置 micromamba"
sudo test -x /usr/lib/sunshinecloud/runtime-tools/uv ||
  die "Debian 包缺少内置 uv"
sudo test -f /usr/lib/sunshinecloud/runtime-tools/manifest.json ||
  die "Debian 包缺少 Runtime 工具版本与校验清单"
sudo python3 - <<'PY'
import hashlib
import json
import pathlib
import re
import subprocess

root = pathlib.Path("/usr/lib/sunshinecloud/runtime-tools")
manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
if manifest.get("schema_version") != 1 or manifest.get("architecture") != "amd64":
    raise SystemExit("unsupported package Runtime tools manifest")
for name in ("micromamba", "uv"):
    expected = manifest["tools"][name]
    bundled = root / name
    installed = pathlib.Path("/opt/sunshinecloud/bin") / name
    for path in (bundled, installed):
        if path.is_symlink() or not path.is_file() or not path.stat().st_mode & 0o111:
            raise SystemExit(f"missing or non-executable {name}: {path}")
    def digest(path):
        value = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                value.update(block)
        return value.hexdigest()
    wanted = expected["binary_sha256"]
    if digest(bundled) != wanted:
        raise SystemExit(f"package payload checksum mismatch for {name}")
    if digest(installed) != wanted:
        raise SystemExit(f"installed Runtime tool does not match package payload: {name}")
    output = subprocess.run(
        [str(installed), "--version"],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ).stdout.strip()
    match = re.match(r"^(?:uv\s+)?(\d+\.\d+\.\d+)(?:\s|$)", output)
    version = match.group(1) if match else ""
    if version != expected["version"]:
        raise SystemExit(f"{name} version mismatch: {output}")
    print(f"{name}: {output} SHA256={wanted}")
PY

phase "11/14 检查 Runtime 与 PyTorch CPU 索引网络"
log "从已安装 Debian 包内置的固定版本资产校验/修复 Runtime 工具（不联网下载）"
run sudo sunshinecloud-admin init-runtime
[[ -x "$MAMBA_BIN" ]] || die "Runtime 工具校验后 micromamba 不存在或不可执行"
[[ -x "$UV_BIN" ]] || die "Runtime 工具校验后 uv 不存在或不可执行"
run "$MAMBA_BIN" --version
run "$UV_BIN" --version

APP_DIR="/apps/automatic1111"
MODEL_DIR="/var/lib/sunshinecloud/automatic1111/models"
MODEL_LOG="/var/log/sunshinecloud/automatic1111.log"
MODEL_SNAPSHOT="$WORK_DIR/model-weights-before-install.json"
MODEL_WATCH_STOP="$WORK_DIR/model-watch-stop"
MODEL_WATCH_FAILURE="$WORK_DIR/model-watch-failure"
snapshot_model_weights() {
  sudo python3 - "$MODEL_DIR" <<'PY'
import hashlib
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
suffixes = {".bin", ".ckpt", ".gguf", ".pt", ".pth", ".safetensors", ".th"}
weights = {}
if root.is_dir():
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in suffixes:
            weights[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
print(json.dumps(weights, sort_keys=True))
PY
}
check_model_downloads() {
  local current_file validation_output grep_rc
  current_file="$WORK_DIR/model-weights-current.json"
  if ! snapshot_model_weights >"$current_file"; then
    printf '%s\n' "Unable to inspect the models directory." >"$MODEL_WATCH_FAILURE"
    sudo supervisorctl -c /etc/supervisor/supervisord.conf \
      stop sunshinecloud-automatic1111 >/dev/null 2>&1 || true
    return 1
  fi
  if ! validation_output="$(
    sudo python3 - "$APP_DIR" "$MODEL_SNAPSHOT" "$current_file" <<'PY'
import hashlib
import json
import pathlib
import subprocess
import sys

application = pathlib.Path(sys.argv[1])
baseline = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
current = json.loads(pathlib.Path(sys.argv[3]).read_text(encoding="utf-8"))
errors = []
for path, digest in baseline.items():
    if current.get(path) != digest:
        errors.append(f"pre-existing model weight changed or disappeared: {path}")
for path, digest in current.items():
    if path in baseline:
        continue
    source = subprocess.run(
        ["git", "-C", str(application), "show", f"HEAD:models/{path}"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    source_digest = hashlib.sha256(source.stdout).hexdigest() if source.returncode == 0 else None
    if source_digest != digest:
        errors.append(f"new model weight is not an unchanged pinned-source asset: {path}")
if errors:
    print("\n".join(errors))
    raise SystemExit(1)
if current.keys() - baseline.keys():
    print("New model weight files match the pinned AUTOMATIC1111 source tree.")
PY
  )"; then
    printf '%s\n' "$validation_output" >"$MODEL_WATCH_FAILURE"
    sudo supervisorctl -c /etc/supervisor/supervisord.conf \
      stop sunshinecloud-automatic1111 >/dev/null 2>&1 || true
    return 1
  fi
  if sudo test -f "$MODEL_LOG"; then
    if sudo grep -Eiq \
      'Downloading.*(checkpoint|model|weights|\.safetensors|\.ckpt|\.pt|\.pth|\.bin|\.th)|huggingface\.co/.*/(resolve|blob)|Fetching.*(checkpoint|model|weights)|https?://[^ ]+\.(safetensors|ckpt|pt|pth|bin|th)' \
      "$MODEL_LOG"; then
      printf '%s\n' "A1111 log contains a model download attempt." >"$MODEL_WATCH_FAILURE"
      sudo supervisorctl -c /etc/supervisor/supervisord.conf \
        stop sunshinecloud-automatic1111 >/dev/null 2>&1 || true
      return 1
    else
      grep_rc=$?
      if (( grep_rc > 1 )); then
        printf 'Unable to inspect A1111 log (grep exit %d).\n' "$grep_rc" \
          >"$MODEL_WATCH_FAILURE"
        sudo supervisorctl -c /etc/supervisor/supervisord.conf \
          stop sunshinecloud-automatic1111 >/dev/null 2>&1 || true
        return 1
      fi
    fi
  fi
}
snapshot_model_weights >"$MODEL_SNAPSHOT"

NETWORK_DIR="$WORK_DIR/network"
mkdir -p "$NETWORK_DIR"
log "对 PyTorch 官方 CPU index 执行真实 GET（不只测试 HEAD）"
if curl --fail --location --silent --show-error \
  --connect-timeout 10 --max-time 45 \
  "$PYTORCH_CPU_INDEX" -o "$NETWORK_DIR/pytorch-cpu-index.html"; then
  log "PyTorch 官方 CPU index GET 成功"
else
  log "WARNING: PyTorch 官方 CPU index GET 失败；不关闭 TLS 校验，继续做 R2 诊断"
  if curl --fail --location --silent --show-error \
    --connect-timeout 10 --max-time 45 \
    "$PYTORCH_R2_INDEX" -o "$NETWORK_DIR/pytorch-r2-index.html"; then
    log "PyTorch R2 index GET 成功。仅记录网络诊断，不擅自修改生产 Manifest 或安装源。"
  else
    log "WARNING: PyTorch 官方 CPU index 与 R2 index 均不可用；实际依赖安装可能失败"
  fi
fi

phase "12/14 安装或检查 AUTOMATIC1111 CPU 环境"
# 不清理已有应用环境；由产品安装器决定首次安装或幂等检查。
(
  while [[ ! -e "$MODEL_WATCH_STOP" ]]; do
    if ! check_model_downloads; then
      exit 1
    fi
    sleep 0.5
  done
) &
MODEL_WATCH_PID=$!
INSTALL_RC=0
run sudo sunshinecloud-admin install "$APP_ID" --backend cpu || INSTALL_RC=$?
: >"$MODEL_WATCH_STOP"
wait "$MODEL_WATCH_PID" || true
MODEL_WATCH_PID=""
if [[ -s "$MODEL_WATCH_FAILURE" ]]; then
  die "安装期间检测到模型下载或修改，已停止 A1111：$(cat "$MODEL_WATCH_FAILURE")"
fi
(( INSTALL_RC == 0 )) || die "AUTOMATIC1111 安装命令失败，退出码：$INSTALL_RC"

APP_ENV="/opt/sunshinecloud/runtimes/environments/automatic1111"
APP_PYTHON="$APP_ENV/bin/python"
sudo test -d "$APP_DIR" || die "A1111 源码目录不存在：$APP_DIR"
[[ -x "$APP_PYTHON" ]] || die "A1111 Python 3.10 环境不存在：$APP_PYTHON"

phase "13/14 Python、PyTorch、CLIP、Stable Diffusion、doctor/status"
sudo -u sdwebui "$APP_PYTHON" - <<'PY'
import sys

print("Python:", sys.version)
assert sys.version_info[:2] == (3, 10), "AUTOMATIC1111 必须运行在 Python 3.10"
import torch

print("torch:", torch.__version__)
import torchvision

print("torchvision:", torchvision.__version__)
import clip

print("clip:", getattr(clip, "__version__", "imported"))
print("CUDA available:", torch.cuda.is_available())
PY

run sudo -u sdwebui bash -c 'cd /tmp && exec "$@"' _ \
  "$UV_BIN" pip check --python "$APP_PYTHON"

SD_REPO=""
for candidate in \
  "$APP_DIR/repositories/stable-diffusion-stability-ai" \
  "$APP_DIR/repositories/stable-diffusion"; do
  if sudo -u sdwebui test -d "$candidate/.git"; then
    SD_REPO="$candidate"
    break
  fi
done
if [[ -n "$SD_REPO" ]]; then
  SD_COMMIT="$(sudo -u sdwebui git -C "$SD_REPO" rev-parse HEAD)"
  EXPECTED_SD_COMMIT="cf1d67a6fd5ea1aa600c4df58e5b47da45f6bdbf"
  [[ "$SD_COMMIT" == "$EXPECTED_SD_COMMIT" ]] ||
    die "Stable Diffusion commit 不匹配：$SD_COMMIT"
  log "Stable Diffusion commit 验证通过：$SD_COMMIT"
else
  die "未找到 Stable Diffusion 固定源码仓库"
fi

run sudo sunshinecloud-doctor
run sudo sunshinecloud-status "$APP_ID"

phase "14/14 Supervisor、应用启动与 HTTP 健康检查"
[[ -f /etc/supervisor/conf.d/sunshinecloud-automatic1111.conf ]] ||
  die "A1111 Supervisor 配置不存在"
sudo systemctl is-active --quiet supervisor || die "Supervisor 服务未运行"

# 从这里开始，应用生命周期只允许通过 SunshineCloud CLI 操作。
# 不使用 supervisorctl reread/update/start/stop/restart 绕过产品入口。
run sudo sunshinecloud-start "$APP_ID"
START_STATUS="$(sudo sunshinecloud-status "$APP_ID")"
log "CLI start 后状态：$START_STATUS"
[[ "$START_STATUS" == "running" ]] ||
  die "CLI start 后状态不是 running：$START_STATUS"

run sudo sunshinecloud-stop "$APP_ID"
STOP_STATUS="$(sudo sunshinecloud-status "$APP_ID")"
log "CLI stop 后状态：$STOP_STATUS"
[[ "$STOP_STATUS" == "stopped" ]] ||
  die "CLI stop 后状态不是 stopped：$STOP_STATUS"

run sudo sunshinecloud-restart "$APP_ID"
RESTART_STATUS="$(sudo sunshinecloud-status "$APP_ID")"
log "CLI restart 后状态：$RESTART_STATUS"
[[ "$RESTART_STATUS" == "running" ]] ||
  die "CLI restart 后状态不是 running：$RESTART_STATUS"

SUPERVISOR_OK=0
for attempt in $(seq 1 60); do
  check_model_downloads
  STATUS="$(sudo sunshinecloud-status "$APP_ID")"
  log "CLI 状态检查 ${attempt}/60：$STATUS"
  if [[ "$STATUS" == "running" ]]; then
    SUPERVISOR_OK=1
    break
  fi
  sleep 5
done
((SUPERVISOR_OK == 1)) || die "CLI 未能确认 A1111 程序处于 RUNNING"

HTTP_OK=0
for attempt in $(seq 1 180); do
  check_model_downloads
  if curl --fail --silent --show-error \
    --connect-timeout 3 --max-time 8 \
    "http://127.0.0.1:${APP_PORT}/" \
    -o "$WORK_DIR/a1111-health.html"; then
    HTTP_OK=1
    log "A1111 HTTP 健康检查通过：第 ${attempt}/180 次"
    break
  fi
  log "等待 A1111 HTTP 服务：${attempt}/180"
  sleep 5
done
((HTTP_OK == 1)) || die "A1111 HTTP 健康检查失败"

if (( SUPERVISOR_WAS_ACTIVE )); then
  SUPERVISOR_OTHER_AFTER="$WORK_DIR/supervisor-other-after.txt"
  capture_other_supervisor_programs \
    "$SUPERVISOR_OTHER_AFTER" "$WORK_DIR/supervisor-status-after.txt"
  if ! diff -u "$SUPERVISOR_OTHER_BEFORE" "$SUPERVISOR_OTHER_AFTER"; then
    die "AUTOMATIC1111 生命周期操作改变了其他 Supervisor 程序组状态"
  fi
  log "其他 Supervisor 程序组状态与验收前一致"
fi

log "最终包版本：$(dpkg-query -W -f='${Version}' "$PACKAGE_NAME")"
log "最终 Supervisor 状态："
sudo supervisorctl -c /etc/supervisor/supervisord.conf status
log "最终 A1111 状态："
run sudo sunshinecloud-status "$APP_ID"
log "本轮实机验收核心流程完成。"
log "注意：CPU 路径通过不代表 CUDA 12.8 / NVIDIA GPU 已验证；本脚本不执行模型下载或图像生成。"
