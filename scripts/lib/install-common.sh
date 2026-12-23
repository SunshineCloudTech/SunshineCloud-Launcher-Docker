#!/usr/bin/env bash
# Shared implementation for the official Ubuntu and Debian installers.
# This file is sourced by scripts/install-ubuntu.sh and scripts/install-debian.sh.

sunshinecloud_install() {
  local expected_id="$1"
  local supported_versions="$2"
  shift 2

  local install_automatic1111=0
  local backend="cpu"
  while (($#)); do
    case "$1" in
      --core-only)
        install_automatic1111=0
        ;;
      --with-automatic1111)
        install_automatic1111=1
        ;;
      --backend)
        shift
        (($#)) || { echo "ERROR: --backend requires cpu or cuda-12.8" >&2; return 2; }
        backend="$1"
        install_automatic1111=1
        ;;
      -h|--help)
        cat <<'HELP'
Usage:
  install-{ubuntu|debian}.sh [--core-only] [--with-automatic1111] [--backend cpu|cuda-12.8]

Options:
  --core-only             Install/upgrade the SunshineCloud core package only (default).
  --with-automatic1111    Also install the AUTOMATIC1111 application using CPU backend.
  --backend BACKEND       Also install AUTOMATIC1111 with cpu or cuda-12.8 backend.
  -h, --help              Show this help.
HELP
        return 0
        ;;
      *)
        echo "ERROR: unknown argument: $1" >&2
        return 2
        ;;
    esac
    shift
  done

  case "$backend" in
    cpu|cuda-12.8) ;;
    *)
      echo "ERROR: unsupported backend '$backend' (expected cpu or cuda-12.8)" >&2
      return 2
      ;;
  esac

  if ((EUID == 0)); then
    echo "ERROR: run this installer as a normal user with sudo access, not as root." >&2
    return 1
  fi
  command -v sudo >/dev/null || { echo "ERROR: sudo is required." >&2; return 1; }
  sudo -v

  if [[ ! -r /etc/os-release ]]; then
    echo "ERROR: cannot read /etc/os-release." >&2
    return 1
  fi
  # shellcheck disable=SC1091
  . /etc/os-release
  if [[ "$ID" != "$expected_id" ]]; then
    echo "ERROR: this installer targets $expected_id, detected $ID." >&2
    return 1
  fi
  case " $supported_versions " in
    *" $VERSION_ID "*) ;;
    *)
      echo "ERROR: unsupported $ID release $VERSION_ID; supported releases: $supported_versions" >&2
      return 1
      ;;
  esac
  if [[ "$(dpkg --print-architecture)" != "amd64" ]]; then
    echo "ERROR: only amd64 is currently supported." >&2
    return 1
  fi

  local script_dir repo_root parent_dir build_marker deb_file payload_dir
  script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
  repo_root="$(cd -- "$script_dir/../.." && pwd -P)"
  parent_dir="$(dirname -- "$repo_root")"
  if [[ ! -w "$parent_dir" ]]; then
    echo "ERROR: dpkg-buildpackage writes its package output to the checkout parent, which is not writable: $parent_dir" >&2
    echo "Move the source checkout under a directory owned by the installing user, then rerun this installer." >&2
    return 1
  fi
  if [[ ! -f "$repo_root/debian/control" || ! -f "$repo_root/debian/rules" || ! -f "$repo_root/pyproject.toml" ]]; then
    echo "ERROR: installer must be run from a complete SunshineCloud source checkout." >&2
    return 1
  fi
  if [[ ! -f "$repo_root/tools/vendor_runtime_tools.py" || ! -f "$repo_root/debian/runtime-tools.lock.json" ]]; then
    echo "ERROR: source checkout is missing the pinned Runtime tool vendor or lock files." >&2
    return 1
  fi

  echo "SunshineCloud installer"
  echo "OS: $PRETTY_NAME"
  echo "Architecture: amd64"
  echo "Source: $repo_root"
  echo "Application installation: $install_automatic1111"
  if ((install_automatic1111)); then
    echo "Application backend: $backend"
  fi

  local build_dependencies=(
    build-essential
    ca-certificates
    debhelper
    dh-python
    dpkg-dev
    pybuild-plugin-pyproject
    python3
    python3-setuptools
  )

  echo "==> Refreshing APT metadata"
  sudo apt-get -o Acquire::http::Timeout=30 \
    -o Acquire::https::Timeout=30 -o Acquire::Retries=2 update

  echo "==> Ensuring the Caddy package dependency is available"
  if dpkg-query -s caddy 2>/dev/null | grep -q '^Status: install ok installed
  sudo apt-get -o Acquire::http::Timeout=30 \
    -o Acquire::https::Timeout=30 -o Acquire::Retries=2 \
    install -y --no-install-recommends "${build_dependencies[@]}"

  echo "==> Checking declared Debian build dependencies"
  (
    cd "$repo_root" || exit 1
    dpkg-checkbuilddeps
  )

  build_marker="$(mktemp "$parent_dir/.sunshinecloud-build-start.XXXXXX")"
  trap 'rm -f -- "$build_marker"' RETURN

  echo "==> Building sunshinecloud-core from the checked-out source"
  (
    cd "$repo_root" || exit 1
    dpkg-buildpackage -us -uc -b
  )

  mapfile -t deb_files < <(
    find "$parent_dir" -maxdepth 1 -type f \
      -name 'sunshinecloud-core_*_amd64.deb' -newer "$build_marker" -print | sort
  )
  if (("${#deb_files[@]}" != 1)); then
    printf 'ERROR: expected exactly one newly built amd64 package; found %s\n' "${#deb_files[@]}" >&2
    printf '%s\n' "${deb_files[@]}" >&2
    return 1
  fi
  deb_file="${deb_files[0]}"

  local package_name package_arch package_version
  package_name="$(dpkg-deb -f "$deb_file" Package)"
  package_arch="$(dpkg-deb -f "$deb_file" Architecture)"
  package_version="$(dpkg-deb -f "$deb_file" Version)"
  [[ "$package_name" == "sunshinecloud-core" ]] || {
    echo "ERROR: unexpected package name: $package_name" >&2
    return 1
  }
  [[ "$package_arch" == "amd64" ]] || {
    echo "ERROR: unexpected package architecture: $package_arch" >&2
    return 1
  }

  echo "==> Verifying package-bundled micromamba and uv before installation"
  payload_dir="$(mktemp -d)"
  if ! dpkg-deb --extract "$deb_file" "$payload_dir"; then
    rm -rf -- "$payload_dir"
    return 1
  fi
  if ! python3 - "$payload_dir" <<'PY'
import hashlib
import json
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(sys.argv[1]) / "usr/lib/sunshinecloud/runtime-tools"
manifest_path = root / "manifest.json"
if not manifest_path.is_file():
    raise SystemExit("package is missing usr/lib/sunshinecloud/runtime-tools/manifest.json")
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
if manifest.get("schema_version") != 1 or manifest.get("architecture") != "amd64":
    raise SystemExit("unsupported package Runtime manifest")
for name in ("micromamba", "uv"):
    metadata = manifest.get("tools", {}).get(name)
    if not isinstance(metadata, dict):
        raise SystemExit(f"Runtime manifest is missing {name}")
    binary = root / name
    if binary.is_symlink() or not binary.is_file() or not binary.stat().st_mode & 0o111:
        raise SystemExit(f"package payload is missing executable {name}")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    if digest != metadata.get("binary_sha256"):
        raise SystemExit(f"package payload SHA256 mismatch for {name}")
    output = subprocess.run(
        [str(binary), "--version"], check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
    ).stdout.strip()
    pattern = r"^uv\s+(\d+\.\d+\.\d+)(?:\s|$)" if name == "uv" else r"^(\d+\.\d+\.\d+)(?:\s|$)"
    match = re.match(pattern, output)
    if not match or match.group(1) != metadata.get("version"):
        raise SystemExit(f"package payload version mismatch for {name}: {output}")
    print(f"{name}: {output}; SHA256={digest}")
PY
  then
    rm -rf -- "$payload_dir"
    return 1
  fi
  rm -rf -- "$payload_dir"

  echo "==> Installing/upgrading the local Debian package"
  echo "Package: $package_name $package_version ($package_arch)"
  sha256sum "$deb_file"
  sudo apt-get -o Acquire::http::Timeout=30 \
    -o Acquire::https::Timeout=30 -o Acquire::Retries=2 \
    install -y "$deb_file"

  echo "==> Verifying installed core package and persistent Runtime tools"
  sudo dpkg -V sunshinecloud-core
  sudo test -x /opt/sunshinecloud/bin/micromamba
  sudo test -x /opt/sunshinecloud/bin/uv
  sudo test -x /usr/lib/sunshinecloud/runtime-tools/micromamba
  sudo test -x /usr/lib/sunshinecloud/runtime-tools/uv
  sudo cmp --silent /usr/lib/sunshinecloud/runtime-tools/micromamba /opt/sunshinecloud/bin/micromamba
  sudo cmp --silent /usr/lib/sunshinecloud/runtime-tools/uv /opt/sunshinecloud/bin/uv
  sudo sunshinecloud-admin init-runtime
  sunshinecloud-version
  /opt/sunshinecloud/bin/micromamba --version
  /opt/sunshinecloud/bin/uv --version

  if ((install_automatic1111)); then
    echo "==> Installing AUTOMATIC1111 through the supported admin CLI"
    sudo sunshinecloud-admin install automatic1111 --backend "$backend"
  else
    echo "Core installation completed. To install the application later:"
    echo "  sudo sunshinecloud-admin install automatic1111 --backend cpu"
    echo "For a preconfigured NVIDIA driver, use --backend cuda-12.8."
  fi

  echo "SunshineCloud installation completed successfully."
  echo "No package purge was performed; the installer does not delete application data, models, outputs, or configuration."
  echo "Built package: $deb_file"
}
 ||
     dpkg-query -s sunshinecloud-caddy 2>/dev/null | grep -q '^Status: install ok installed
  sudo apt-get -o Acquire::http::Timeout=30 \
    -o Acquire::https::Timeout=30 -o Acquire::Retries=2 \
    install -y --no-install-recommends "${build_dependencies[@]}"

  echo "==> Checking declared Debian build dependencies"
  (
    cd "$repo_root" || exit 1
    dpkg-checkbuilddeps
  )

  build_marker="$(mktemp "$parent_dir/.sunshinecloud-build-start.XXXXXX")"
  trap 'rm -f -- "$build_marker"' RETURN

  echo "==> Building sunshinecloud-core from the checked-out source"
  (
    cd "$repo_root" || exit 1
    dpkg-buildpackage -us -uc -b
  )

  mapfile -t deb_files < <(
    find "$parent_dir" -maxdepth 1 -type f \
      -name 'sunshinecloud-core_*_amd64.deb' -newer "$build_marker" -print | sort
  )
  if (("${#deb_files[@]}" != 1)); then
    printf 'ERROR: expected exactly one newly built amd64 package; found %s\n' "${#deb_files[@]}" >&2
    printf '%s\n' "${deb_files[@]}" >&2
    return 1
  fi
  deb_file="${deb_files[0]}"

  local package_name package_arch package_version
  package_name="$(dpkg-deb -f "$deb_file" Package)"
  package_arch="$(dpkg-deb -f "$deb_file" Architecture)"
  package_version="$(dpkg-deb -f "$deb_file" Version)"
  [[ "$package_name" == "sunshinecloud-core" ]] || {
    echo "ERROR: unexpected package name: $package_name" >&2
    return 1
  }
  [[ "$package_arch" == "amd64" ]] || {
    echo "ERROR: unexpected package architecture: $package_arch" >&2
    return 1
  }

  echo "==> Verifying package-bundled micromamba and uv before installation"
  payload_dir="$(mktemp -d)"
  if ! dpkg-deb --extract "$deb_file" "$payload_dir"; then
    rm -rf -- "$payload_dir"
    return 1
  fi
  if ! python3 - "$payload_dir" <<'PY'
import hashlib
import json
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(sys.argv[1]) / "usr/lib/sunshinecloud/runtime-tools"
manifest_path = root / "manifest.json"
if not manifest_path.is_file():
    raise SystemExit("package is missing usr/lib/sunshinecloud/runtime-tools/manifest.json")
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
if manifest.get("schema_version") != 1 or manifest.get("architecture") != "amd64":
    raise SystemExit("unsupported package Runtime manifest")
for name in ("micromamba", "uv"):
    metadata = manifest.get("tools", {}).get(name)
    if not isinstance(metadata, dict):
        raise SystemExit(f"Runtime manifest is missing {name}")
    binary = root / name
    if binary.is_symlink() or not binary.is_file() or not binary.stat().st_mode & 0o111:
        raise SystemExit(f"package payload is missing executable {name}")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    if digest != metadata.get("binary_sha256"):
        raise SystemExit(f"package payload SHA256 mismatch for {name}")
    output = subprocess.run(
        [str(binary), "--version"], check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
    ).stdout.strip()
    pattern = r"^uv\s+(\d+\.\d+\.\d+)(?:\s|$)" if name == "uv" else r"^(\d+\.\d+\.\d+)(?:\s|$)"
    match = re.match(pattern, output)
    if not match or match.group(1) != metadata.get("version"):
        raise SystemExit(f"package payload version mismatch for {name}: {output}")
    print(f"{name}: {output}; SHA256={digest}")
PY
  then
    rm -rf -- "$payload_dir"
    return 1
  fi
  rm -rf -- "$payload_dir"

  echo "==> Installing/upgrading the local Debian package"
  echo "Package: $package_name $package_version ($package_arch)"
  sha256sum "$deb_file"
  sudo apt-get -o Acquire::http::Timeout=30 \
    -o Acquire::https::Timeout=30 -o Acquire::Retries=2 \
    install -y "$deb_file"

  echo "==> Verifying installed core package and persistent Runtime tools"
  sudo dpkg -V sunshinecloud-core
  sudo test -x /opt/sunshinecloud/bin/micromamba
  sudo test -x /opt/sunshinecloud/bin/uv
  sudo test -x /usr/lib/sunshinecloud/runtime-tools/micromamba
  sudo test -x /usr/lib/sunshinecloud/runtime-tools/uv
  sudo cmp --silent /usr/lib/sunshinecloud/runtime-tools/micromamba /opt/sunshinecloud/bin/micromamba
  sudo cmp --silent /usr/lib/sunshinecloud/runtime-tools/uv /opt/sunshinecloud/bin/uv
  sudo sunshinecloud-admin init-runtime
  sunshinecloud-version
  /opt/sunshinecloud/bin/micromamba --version
  /opt/sunshinecloud/bin/uv --version

  if ((install_automatic1111)); then
    echo "==> Installing AUTOMATIC1111 through the supported admin CLI"
    sudo sunshinecloud-admin install automatic1111 --backend "$backend"
  else
    echo "Core installation completed. To install the application later:"
    echo "  sudo sunshinecloud-admin install automatic1111 --backend cpu"
    echo "For a preconfigured NVIDIA driver, use --backend cuda-12.8."
  fi

  echo "SunshineCloud installation completed successfully."
  echo "No package purge was performed; the installer does not delete application data, models, outputs, or configuration."
  echo "Built package: $deb_file"
}
; then
    echo "An existing Caddy provider is installed; leaving it unchanged."
  else
    if ! apt-cache policy caddy | grep -Eq '^[[:space:]]*Candidate: [^()]'; then
      echo "Caddy is not available from the configured APT sources; adding the official Caddy stable repository."
      sudo apt-get install -y --no-install-recommends \
        apt-transport-https ca-certificates curl debian-archive-keyring debian-keyring gpg
      sudo install -d -m 0755 /usr/share/keyrings
      curl --connect-timeout 10 --max-time 60 \
        --fail --location --silent --show-error \
        https://dl.cloudsmith.io/public/caddy/stable/gpg.key |
        sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
      sudo chmod 0644 /usr/share/keyrings/caddy-stable-archive-keyring.gpg
      curl --connect-timeout 10 --max-time 60 \
        --fail --location --silent --show-error \
        https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt |
        sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
      sudo apt-get -o Acquire::http::Timeout=30 \
        -o Acquire::https::Timeout=30 -o Acquire::Retries=2 update
    fi
    sudo apt-get install -y --no-install-recommends caddy
  fi

  echo "==> Installing Debian package build dependencies"
  sudo apt-get -o Acquire::http::Timeout=30 \
    -o Acquire::https::Timeout=30 -o Acquire::Retries=2 \
    install -y --no-install-recommends "${build_dependencies[@]}"

  echo "==> Checking declared Debian build dependencies"
  (
    cd "$repo_root" || exit 1
    dpkg-checkbuilddeps
  )

  build_marker="$(mktemp "$parent_dir/.sunshinecloud-build-start.XXXXXX")"
  trap 'rm -f -- "$build_marker"' RETURN

  echo "==> Building sunshinecloud-core from the checked-out source"
  (
    cd "$repo_root" || exit 1
    dpkg-buildpackage -us -uc -b
  )

  mapfile -t deb_files < <(
    find "$parent_dir" -maxdepth 1 -type f \
      -name 'sunshinecloud-core_*_amd64.deb' -newer "$build_marker" -print | sort
  )
  if (("${#deb_files[@]}" != 1)); then
    printf 'ERROR: expected exactly one newly built amd64 package; found %s\n' "${#deb_files[@]}" >&2
    printf '%s\n' "${deb_files[@]}" >&2
    return 1
  fi
  deb_file="${deb_files[0]}"

  local package_name package_arch package_version
  package_name="$(dpkg-deb -f "$deb_file" Package)"
  package_arch="$(dpkg-deb -f "$deb_file" Architecture)"
  package_version="$(dpkg-deb -f "$deb_file" Version)"
  [[ "$package_name" == "sunshinecloud-core" ]] || {
    echo "ERROR: unexpected package name: $package_name" >&2
    return 1
  }
  [[ "$package_arch" == "amd64" ]] || {
    echo "ERROR: unexpected package architecture: $package_arch" >&2
    return 1
  }

  echo "==> Verifying package-bundled micromamba and uv before installation"
  payload_dir="$(mktemp -d)"
  if ! dpkg-deb --extract "$deb_file" "$payload_dir"; then
    rm -rf -- "$payload_dir"
    return 1
  fi
  if ! python3 - "$payload_dir" <<'PY'
import hashlib
import json
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(sys.argv[1]) / "usr/lib/sunshinecloud/runtime-tools"
manifest_path = root / "manifest.json"
if not manifest_path.is_file():
    raise SystemExit("package is missing usr/lib/sunshinecloud/runtime-tools/manifest.json")
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
if manifest.get("schema_version") != 1 or manifest.get("architecture") != "amd64":
    raise SystemExit("unsupported package Runtime manifest")
for name in ("micromamba", "uv"):
    metadata = manifest.get("tools", {}).get(name)
    if not isinstance(metadata, dict):
        raise SystemExit(f"Runtime manifest is missing {name}")
    binary = root / name
    if binary.is_symlink() or not binary.is_file() or not binary.stat().st_mode & 0o111:
        raise SystemExit(f"package payload is missing executable {name}")
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    if digest != metadata.get("binary_sha256"):
        raise SystemExit(f"package payload SHA256 mismatch for {name}")
    output = subprocess.run(
        [str(binary), "--version"], check=True, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
    ).stdout.strip()
    pattern = r"^uv\s+(\d+\.\d+\.\d+)(?:\s|$)" if name == "uv" else r"^(\d+\.\d+\.\d+)(?:\s|$)"
    match = re.match(pattern, output)
    if not match or match.group(1) != metadata.get("version"):
        raise SystemExit(f"package payload version mismatch for {name}: {output}")
    print(f"{name}: {output}; SHA256={digest}")
PY
  then
    rm -rf -- "$payload_dir"
    return 1
  fi
  rm -rf -- "$payload_dir"

  echo "==> Installing/upgrading the local Debian package"
  echo "Package: $package_name $package_version ($package_arch)"
  sha256sum "$deb_file"
  sudo apt-get -o Acquire::http::Timeout=30 \
    -o Acquire::https::Timeout=30 -o Acquire::Retries=2 \
    install -y "$deb_file"

  echo "==> Verifying installed core package and persistent Runtime tools"
  sudo dpkg -V sunshinecloud-core
  sudo test -x /opt/sunshinecloud/bin/micromamba
  sudo test -x /opt/sunshinecloud/bin/uv
  sudo test -x /usr/lib/sunshinecloud/runtime-tools/micromamba
  sudo test -x /usr/lib/sunshinecloud/runtime-tools/uv
  sudo cmp --silent /usr/lib/sunshinecloud/runtime-tools/micromamba /opt/sunshinecloud/bin/micromamba
  sudo cmp --silent /usr/lib/sunshinecloud/runtime-tools/uv /opt/sunshinecloud/bin/uv
  sudo sunshinecloud-admin init-runtime
  sunshinecloud-version
  /opt/sunshinecloud/bin/micromamba --version
  /opt/sunshinecloud/bin/uv --version

  if ((install_automatic1111)); then
    echo "==> Installing AUTOMATIC1111 through the supported admin CLI"
    sudo sunshinecloud-admin install automatic1111 --backend "$backend"
  else
    echo "Core installation completed. To install the application later:"
    echo "  sudo sunshinecloud-admin install automatic1111 --backend cpu"
    echo "For a preconfigured NVIDIA driver, use --backend cuda-12.8."
  fi

  echo "SunshineCloud installation completed successfully."
  echo "No package purge was performed; the installer does not delete application data, models, outputs, or configuration."
  echo "Built package: $deb_file"
}
