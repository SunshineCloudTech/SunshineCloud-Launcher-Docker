import argparse
import json
import os
import platform
import pwd
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__
from .adapters import ADAPTERS
from .errors import NotInstalledError, SunshineCloudError, UnsupportedApplicationError
from .hardware import cuda_runtime_status, nvidia_status
from .logging import configure_logging
from .manifest import list_manifests, load_manifest
from .permissions import require_administrator, require_application_access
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

    lifecycle = ("launch", "start", "stop", "restart", "status", "logs", "install", "upgrade", "reconfigure", "uninstall")
    for command in lifecycle:
        item = subcommands.add_parser(command)
        item.add_argument("application")
        if command in ("launch", "install", "upgrade"):
            item.add_argument("--backend", choices=("cpu", "cuda-12.6", "cuda-12.8"), default="cpu")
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
            require_administrator()
            record = initialize_core_tools()
            print(json.dumps(record, indent=2, sort_keys=True))
            return 0
        if args.command == "doctor":
            return doctor()

        adapter = adapter_for(args.application)
        if args.command == "launch":
            state = Path("/var/lib/sunshinecloud/apps") / f"{args.application}.json"
            if not state.is_file():
                require_administrator()
                adapter.install(args.backend)
            else:
                require_application_access()
            adapter.start()
            print(f"{args.application}: {adapter.status()}")
            return 0
        if args.command == "install":
            require_administrator()
            adapter.install(args.backend)
            print(f"{args.application}: installed")
            return 0
        if args.command == "start":
            require_application_access()
            adapter.start()
            print(f"{args.application}: started")
            return 0
        if args.command == "stop":
            require_application_access()
            adapter.stop()
            print(f"{args.application}: stopped")
            return 0
        if args.command == "restart":
            require_application_access()
            adapter.restart()
            print(f"{args.application}: restarted")
            return 0
        if args.command == "status":
            require_application_access()
            print(adapter.status())
            return 0
        if args.command == "logs":
            require_application_access()
            print(adapter.logs(args.lines))
            return 0
        if args.command == "upgrade":
            require_administrator()
            adapter.upgrade(args.backend)
            print(f"{args.application}: upgraded")
            return 0
        if args.command == "reconfigure":
            require_administrator()
            if adapter.reconfigure_service():
                print(f"{args.application}: service configuration synchronized")
            else:
                print(f"{args.application}: not installed; nothing to reconfigure")
            return 0
        if args.command == "uninstall":
            require_administrator()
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
            require_application_access()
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
    gpu = nvidia_status()
    print(f"NVIDIA nvidia-smi: {'present' if gpu['nvidia_smi'] else 'not exposed'}")
    print(f"NVIDIA GPUs visible to host: {len(gpu['gpus'])}")
    for gpu_name in gpu["gpus"]:
        print(f"  {gpu_name}")
    if gpu.get("error"):
        print(f"NVIDIA host visibility error: {gpu['error']}")
    failed = False
    for manifest in list_manifests():
        adapter = adapter_for(manifest.id)
        report = adapter.installation_report()
        print(f"{manifest.id}: {report['state']}")
        if report["state"] in ("incomplete", "unhealthy"):
            failed = True
        for issue in report["issues"]:
            print(f"  {issue}")
        try:
            record = adapter._installation_record()
        except SunshineCloudError as exc:
            record = None
            print(f"  GPU runtime diagnostic: unavailable ({exc})")
        if record and record.get("backend") in ("cuda-12.6", "cuda-12.8"):
            if not gpu.get("gpu_present"):
                print("  CUDA runtime: skipped (no NVIDIA GPU visible; real-device test deferred)")
                continue
            runtime = cuda_runtime_status(
                Path(manifest.environment_path) / "bin" / "python"
            )
            if runtime.get("available"):
                print(
                    f"  CUDA runtime: available; {runtime.get('device_name')} "
                    f"(compute capability {runtime.get('compute_capability')}); "
                    f"PyTorch {runtime.get('torch_version')}, "
                    f"CUDA {runtime.get('cuda_runtime')}"
                )
            else:
                print(f"  CUDA runtime: unavailable ({runtime.get('error', 'unknown error')})")
    return 1 if failed else 0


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


def _application_runtime_context(adapter):
    manifest = adapter.manifest
    if os.geteuid() == 0:
        raise SunshineCloudError("application processes must not run as root")
    try:
        current_user = pwd.getpwuid(os.geteuid()).pw_name
    except KeyError as exc:
        raise SunshineCloudError("current application user is not registered") from exc
    if current_user != manifest.user:
        raise SunshineCloudError(
            f"{manifest.name} must run as {manifest.user}, not {current_user}"
        )

    replacements = {
        "application": manifest.application_path,
        "environment": manifest.environment_path,
        "data": manifest.data_path,
    }
    command = [
        token.format_map(replacements)
        for token in manifest.launch_command
    ]
    executable = command[0]
    if (("/" in executable and not Path(executable).is_file())
            or ("/" not in executable and shutil.which(executable) is None)):
        raise SunshineCloudError(f"application launch executable is missing: {executable}")
    working_directory = Path(manifest.application_path)
    if not working_directory.is_dir():
        raise SunshineCloudError(
            f"application working directory is missing: {working_directory}"
        )

    env = os.environ.copy()
    for name, setting in manifest.launch_environment:
        env[name] = setting.format_map(replacements)
    return command, env, working_directory


def _run_automatic1111_extension_installers(adapter, command, env, working_directory):
    """Run only A1111's extension installers, without its full environment preparation."""
    manifest = adapter.manifest
    if manifest.id != "automatic1111":
        return

    record = adapter._installation_record()
    if not isinstance(record, dict):
        raise SunshineCloudError(
            "AUTOMATIC1111 installation record is missing; refusing to run extension installers"
        )
    backend = record.get("backend")
    spec = manifest.pytorch.get(backend)
    if spec is None:
        raise SunshineCloudError(
            f"AUTOMATIC1111 installation record has an unsupported backend: {backend!r}"
        )

    pinned_packages = [f"torch=={spec.torch}", f"torchvision=={spec.torchvision}"]
    if spec.torchaudio:
        pinned_packages.append(f"torchaudio=={spec.torchaudio}")

    constraint_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix="sunshinecloud-a1111-extension-constraints-",
            suffix=".txt",
            delete=False,
        ) as constraints:
            constraints.write("\n".join(pinned_packages) + "\n")
            constraint_path = Path(constraints.name)

        extension_env = env.copy()
        extension_env["PIP_CONSTRAINT"] = str(constraint_path)
        installer_code = (
            "import sys\\n"
            "sys.argv = sys.argv[1:]\\n"
            "from modules import errors, launch_utils\\n"
            "failures = []\\n"
            "def _record_extension_error(message, *, exc_info=False):\\n"
            "    failures.append(str(message))\\n"
            "    print('*** Extension installer failed: ' + str(message), file=sys.stderr)\\n"
            "errors.report = _record_extension_error\\n"
            f"launch_utils.run_extensions_installers({str(Path(manifest.data_path) / 'config.json')!r})\\n"
            "if failures:\\n"
            "    raise RuntimeError('Extension dependency installation failed: ' + '; '.join(failures))\\n"
        )
        print("Preparing AUTOMATIC1111 extension dependencies...")
        subprocess.run(
            [command[0], "-c", installer_code, *command[1:]],
            cwd=working_directory,
            env=extension_env,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise SunshineCloudError(
            "AUTOMATIC1111 extension dependency installation failed; "
            "see the preceding extension installer output"
        ) from exc
    finally:
        if constraint_path is not None:
            constraint_path.unlink(missing_ok=True)


def internal_install_extensions_entry() -> int:
    if len(sys.argv) != 2:
        print(
            "usage: sunshinecloud-internal-install-extensions <application-id>",
            file=sys.stderr,
        )
        return 2
    try:
        adapter = adapter_for(sys.argv[1])
        command, env, working_directory = _application_runtime_context(adapter)
        _run_automatic1111_extension_installers(
            adapter, command, env, working_directory
        )
        print(f"{sys.argv[1]}: extension dependency installation complete")
        return 0
    except (OSError, SunshineCloudError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def internal_run_entry() -> int:
    if len(sys.argv) != 2:
        print("usage: sunshinecloud-internal-run <application-id>", file=sys.stderr)
        return 2
    try:
        adapter = adapter_for(sys.argv[1])
        command, env, working_directory = _application_runtime_context(adapter)
        _run_automatic1111_extension_installers(
            adapter, command, env, working_directory
        )
        os.chdir(working_directory)
        os.execvpe(command[0], command, env)
    except (OSError, SunshineCloudError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def internal_supervisor_entry() -> int:
    if os.geteuid() != 0:
        print("restricted Supervisor helper must run as root", file=sys.stderr)
        return 1
    if len(sys.argv) != 3:
        print(
            "usage: sunshinecloud-internal-supervisor <application-id> <action>",
            file=sys.stderr,
        )
        return 2
    application_id, action = sys.argv[1:]
    if action not in ("start", "stop", "restart", "status"):
        print(f"unsupported Supervisor action: {action}", file=sys.stderr)
        return 2
    try:
        adapter = adapter_for(application_id)
        if action == "start":
            adapter.start()
        elif action == "stop":
            adapter.stop()
        elif action == "restart":
            adapter.restart()
        else:
            print(adapter.status())
        return 0
    except (SunshineCloudError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def admin_entry() -> int:
    if os.geteuid() != 0:
        print(
            "sunshinecloud-admin must be invoked through sudo by a micromamba-admin member",
            file=sys.stderr,
        )
        return 1
    args = sys.argv[1:]
    if not args or args[0] not in ("install", "upgrade", "reconfigure", "uninstall", "launch", "init-runtime"):
        print(
            "usage: sunshinecloud-admin {install|upgrade|uninstall|launch|init-runtime} [arguments]",
            file=sys.stderr,
        )
        return 2
    return application_lifecycle(args)
