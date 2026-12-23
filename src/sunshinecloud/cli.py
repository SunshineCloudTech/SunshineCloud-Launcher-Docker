import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .adapters import ADAPTERS
from .errors import NotInstalledError, SunshineCloudError, UnsupportedApplicationError
from .hardware import nvidia_status
from .logging import configure_logging
from .manifest import list_manifests, load_manifest
from .runtime import initialize_core_tools


def adapter_for(application_id: str):
    manifest = load_manifest(application_id)
    adapter_class = ADAPTERS.get(application_id)
    if adapter_class is None:
        raise UnsupportedApplicationError(
            f"application {application_id} is registered but has no implementation"
        )
    return adapter_class(manifest)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sunshinecloud")
    parser.add_argument("-v", "--verbose", action="store_true")
    subcommands = parser.add_subparsers(dest="command", required=True)

    lifecycle = ("launch", "start", "stop", "restart", "status", "logs", "install", "upgrade", "uninstall")
    for command in lifecycle:
        item = subcommands.add_parser(command)
        item.add_argument("application")
        if command in ("launch", "install", "upgrade"):
            item.add_argument("--backend", choices=("cpu", "cuda-12.8"), default="cpu")
        if command == "logs":
            item.add_argument("--lines", type=int, default=200)
        if command == "uninstall":
            item.add_argument("--purge-data", action="store_true")

    subcommands.add_parser("list")
    subcommands.add_parser("version")
    subcommands.add_parser("doctor")
    subcommands.add_parser("init-runtime")
    subcommands.add_parser("health")
    subcommands.choices["health"].add_argument("application")
    return parser


def application_lifecycle(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logger = configure_logging(args.verbose)
    try:
        if args.command == "list":
            for manifest in list_manifests():
                print(f"{manifest.id}\t{manifest.name}\tv{manifest.version}")
            return 0
        if args.command == "version":
            print(__version__)
            return 0
        if args.command == "init-runtime":
            record = initialize_core_tools()
            print(json.dumps(record, indent=2, sort_keys=True))
            return 0
        if args.command == "doctor":
            return doctor()

        adapter = adapter_for(args.application)
        if args.command == "launch":
            from pathlib import Path
            state = Path("/var/lib/sunshinecloud/apps") / f"{args.application}.json"
            if not state.is_file():
                adapter.install(args.backend)
            adapter.start()
            print(f"{args.application}: {adapter.status()}")
            return 0
        if args.command == "install":
            adapter.install(args.backend)
            print(f"{args.application}: installed")
            return 0
        if args.command == "start":
            adapter.start()
            print(f"{args.application}: started")
            return 0
        if args.command == "stop":
            adapter.stop()
            print(f"{args.application}: stopped")
            return 0
        if args.command == "restart":
            adapter.restart()
            print(f"{args.application}: restarted")
            return 0
        if args.command == "status":
            print(adapter.status())
            return 0
        if args.command == "logs":
            print(adapter.logs(args.lines))
            return 0
        if args.command == "upgrade":
            adapter.upgrade(args.backend)
            print(f"{args.application}: upgraded")
            return 0
        if args.command == "uninstall":
            if args.purge_data:
                confirm = input(
                    f"Delete persistent data for {args.application}? Type {args.application} to confirm: "
                )
                if confirm != args.application:
                    print("uninstall cancelled", file=sys.stderr)
                    return 2
            adapter.uninstall(args.purge_data)
            print(f"{args.application}: uninstalled")
            return 0
        if args.command == "health":
            return 0 if adapter.healthcheck() else 1
        return 2
    except (SunshineCloudError, UnsupportedApplicationError, NotInstalledError, ValueError) as exc:
        logger.error("%s", exc)
        return 1


def doctor() -> int:
    print(f"SunshineCloud {__version__}")
    print(f"OS: {platform.system()} {platform.release()} ({platform.machine()})")
    print(f"micromamba: {'present' if Path('/opt/sunshinecloud/bin/micromamba').is_file() else 'missing'}")
    print(f"uv: {'present' if Path('/opt/sunshinecloud/bin/uv').is_file() else 'missing'}")
    print(f"supervisorctl: {'present' if shutil.which('supervisorctl') else 'missing'}")
    print(f"caddy: {'present' if shutil.which('caddy') else 'missing'}")
    gpu = nvidia_status()
    print(f"NVIDIA nvidia-smi: {'present' if gpu['nvidia_smi'] else 'missing'}")
    print(f"NVIDIA GPUs: {len(gpu['gpus'])}")
    for gpu_name in gpu["gpus"]:
        print(f"  {gpu_name}")
    for manifest in list_manifests():
        state = Path("/var/lib/sunshinecloud/apps") / f"{manifest.id}.json"
        print(f"{manifest.id}: {'installed' if state.is_file() else 'not installed'}")
    return 0


def main() -> int:
    return application_lifecycle(sys.argv[1:])


def _lifecycle_entry(operation: str) -> int:
    args = sys.argv[1:]
    if not args:
        print(f"usage: sunshinecloud-{operation} <application-id>", file=sys.stderr)
        return 2
    argv = [operation, args[0]]
    argv.extend(args[1:])
    return application_lifecycle(argv)


def launch_entry() -> int:
    raise SystemExit(_lifecycle_entry("launch"))


def start_entry() -> int:
    raise SystemExit(_lifecycle_entry("start"))


def stop_entry() -> int:
    raise SystemExit(_lifecycle_entry("stop"))


def restart_entry() -> int:
    raise SystemExit(_lifecycle_entry("restart"))


def status_entry() -> int:
    raise SystemExit(_lifecycle_entry("status"))


def logs_entry() -> int:
    raise SystemExit(_lifecycle_entry("logs"))


def install_entry() -> int:
    raise SystemExit(_lifecycle_entry("install"))


def upgrade_entry() -> int:
    raise SystemExit(_lifecycle_entry("upgrade"))


def uninstall_entry() -> int:
    raise SystemExit(_lifecycle_entry("uninstall"))


def list_entry() -> int:
    raise SystemExit(application_lifecycle(["list"]))


def version_entry() -> int:
    raise SystemExit(application_lifecycle(["version"]))


def doctor_entry() -> int:
    raise SystemExit(application_lifecycle(["doctor"]))


def init_runtime_entry() -> int:
    raise SystemExit(application_lifecycle(["init-runtime"]))


def internal_run_entry() -> int:
    if len(sys.argv) < 2:
        print("usage: sunshinecloud-internal-run <application-id>", file=sys.stderr)
        return 2
    application_id = sys.argv[1]
    try:
        adapter = adapter_for(application_id)
    except (SunshineCloudError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    manifest = adapter.manifest
    python = Path(manifest.environment_path) / "bin" / "python"
    launch = Path(manifest.application_path) / "launch.py"
    if not python.is_file() or not launch.is_file():
        print("AUTOMATIC1111 installation is incomplete", file=sys.stderr)
        return 1
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    command = [
        str(python), str(launch),
        *manifest.launch_args,
        "--port", str(manifest.port),
        "--data-dir", manifest.data_path,
    ]
    try:
        return subprocess.call(command, cwd=manifest.application_path, env=env)
    except OSError as exc:
        print(str(exc), file=sys.stderr)
        return 1
