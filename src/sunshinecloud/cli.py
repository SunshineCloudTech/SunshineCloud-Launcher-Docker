import argparse
import json
import os
import platform
import pwd
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from .adapters import create_adapter
from .errors import NotInstalledError, SunshineCloudError, UnsupportedApplicationError
from .config import load_config
from .hardware import cuda_runtime_status, nvidia_status, validate_cuda_backend_host
from .logging import configure_logging, operation_log, read_operation_logs
from .operation_manager import OperationManager
from .manifest import list_manifests, load_manifest
from .permissions import authorize_command
from .runtime import initialize_core_tools
from .models import ensure_preloaded_model, release_model_reference, verify_preloaded_model


def adapter_for(application_id: str):
    manifest = load_manifest(application_id)
    return create_adapter(manifest)


def _operation_manager() -> OperationManager:
    return OperationManager(operation_log)


def _validate_operation(adapter, operation: str, backend: str | None = None) -> None:
    validator = getattr(adapter, "validate_operation", None)
    if validator is not None:
        validator(operation, backend)


def _verify_operation(adapter, operation: str) -> None:
    verifier = getattr(adapter, "verify_operation", None)
    if verifier is not None:
        verifier(operation)


def _start_and_verify_adapter(adapter) -> None:
    adapter.start()
    waiter = getattr(adapter, "wait_for_healthcheck", None)
    if callable(waiter) and not waiter():
        try:
            adapter.stop()
        except SunshineCloudError:
            pass
        raise SunshineCloudError(
            f"{adapter.manifest.id} failed its health check after verified model preload"
        )


def _host_backend_start_is_deferred(adapter, backend: str | None) -> bool:
    result = _validate_host_backend(adapter, backend)
    return isinstance(result, dict) and result.get("status") == "deferred"


def _validate_host_backend(
    adapter,
    backend: str | None,
    status: dict | None = None,
    *,
    require_gpu: bool = False,
) -> dict | None:
    if backend is None or backend == "cpu":
        return None
    spec = adapter.manifest.pytorch.get(backend)
    result = validate_cuda_backend_host(
        backend, status or nvidia_status(), spec, adapter.manifest.multi_gpu_policy
    )
    for warning in result.get("warnings", []):
        print(f"WARNING: {warning}", file=sys.stderr)
    if require_gpu and result.get("status") == "deferred":
        raise SunshineCloudError(
            f"{backend} software is installed, but service start is deferred because no NVIDIA GPU is visible"
        )
    return result


def _read_install_record(adapter) -> dict:
    record_path = Path("/var/lib/sunshinecloud/apps") / f"{adapter.manifest.id}.json"
    if record_path.is_symlink() or not record_path.is_file():
        raise SunshineCloudError(f"installation record is missing or unsafe: {record_path}")
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SunshineCloudError(f"cannot read installation record {record_path}: {exc}") from exc
    if not isinstance(record, dict):
        raise SunshineCloudError(f"invalid installation record: {record_path}")
    return record


def _validate_installed_host_backend(adapter, *, require_gpu: bool = True) -> dict | None:
    record = _read_install_record(adapter)
    return _validate_host_backend(adapter, record.get("backend"), require_gpu=require_gpu)


def _resolve_backend(adapter, requested_backend: str | None, config=None) -> str | None:
    capabilities = adapter.capabilities
    supported = capabilities.compute_backends
    if not supported:
        if requested_backend is not None:
            raise UnsupportedApplicationError(
                f"{adapter.manifest.id} does not support compute backend selection"
            )
        return None
    settings = (config.applications.get(adapter.manifest.id) if config is not None else None)
    if settings is not None and not settings.enabled:
        raise UnsupportedApplicationError(f"{adapter.manifest.id} is disabled by platform configuration")
    backend = requested_backend or (settings.compute_backend if settings else None) or capabilities.default_compute_backend
    if backend is None:
        raise SunshineCloudError(
            f"{adapter.manifest.id} requires an explicit compute backend"
        )
    if backend not in supported:
        choices = ", ".join(supported)
        raise SunshineCloudError(
            f"unsupported compute backend {backend!r} for {adapter.manifest.id}; supported: {choices}"
        )
    return backend


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sunshinecloud")
    parser.add_argument("-v", "--verbose", action="store_true")
    subcommands = parser.add_subparsers(dest="command", required=True)

    lifecycle = ("launch", "start", "stop", "restart", "status", "logs", "install", "upgrade", "reconfigure", "uninstall")
    for command in lifecycle:
        item = subcommands.add_parser(command)
        item.add_argument("application")
        if command in ("launch", "install", "upgrade"):
            item.add_argument("--backend", help="select an application-supported compute backend")
        if command in ("launch", "install"):
            item.add_argument("--model", help="preload a manifest-declared model during installation")
        if command == "logs":
            item.add_argument("--lines", type=int, default=200)
            item.add_argument("--operations", action="store_true", help="show the latest administrative operation log")
            item.add_argument("--list-operations", action="store_true", help="list saved administrative operation logs")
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
        config = load_config()
        logger = configure_logging(args.verbose, config.log_level)
        if args.command == "list":
            for manifest in list_manifests():
                print(f"{manifest.id}\t{manifest.name}\tv{manifest.version}")
            return 0
        if args.command == "version":
            print(__version__)
            return 0
        if args.command == "init-runtime":
            authorize_command("init-runtime")
            with _operation_manager().run("core", "init-runtime", None, ["init-runtime"]) as log_path:
                print(f"Runtime initialization log: {log_path}", file=sys.stderr)
                record = initialize_core_tools()
            print(json.dumps(record, indent=2, sort_keys=True))
            return 0
        if args.command == "doctor":
            return doctor()

        adapter = adapter_for(args.application)
        backend = _resolve_backend(adapter, getattr(args, "backend", None), config)
        if args.command == "launch":
            state = Path("/var/lib/sunshinecloud/apps") / f"{args.application}.json"
            authorize_command("launch", application_installed=state.is_file())
            model_id = getattr(args, "model", None)
            command = ["launch", args.application]
            if backend:
                command.extend(["--backend", backend])
            if model_id:
                command.extend(["--model", model_id])
            if not state.is_file():
                install_model_id = model_id or adapter.manifest.default_model
                if not model_id:
                    command.extend(["--model", install_model_id])
                with _operation_manager().run(
                    args.application,
                    "launch",
                    backend,
                    command,
                    precondition=lambda: _validate_operation(adapter, "launch", backend),
                    postcondition=lambda: _verify_operation(adapter, "launch"),
                ) as log_path:
                    print(f"Deployment log: {log_path}", file=sys.stderr)
                    _validate_host_backend(adapter, backend)
                    adapter.install(backend, defer_start=True)
                    model = ensure_preloaded_model(adapter.manifest, install_model_id)
                    _validate_host_backend(adapter, backend, require_gpu=True)
                    _start_and_verify_adapter(adapter)
                print(f"{args.application}: {adapter.status()} (model {model['id']} ready)")
            else:
                installed_backend = _read_install_record(adapter).get("backend")
                if args.backend and args.backend != installed_backend:
                    raise SunshineCloudError(
                        f"{args.application} is installed with backend {installed_backend!r}; "
                        f"launch cannot change it to {args.backend!r}. Use the administrator install/upgrade flow."
                    )
                backend = installed_backend
                command = ["launch", args.application]
                if backend:
                    command.extend(["--backend", backend])
                if model_id:
                    command.extend(["--model", model_id])
                    authorize_command("install")
                with _operation_manager().run(
                    args.application,
                    "start",
                    backend,
                    command,
                    precondition=lambda: _validate_operation(adapter, "start"),
                    postcondition=lambda: _verify_operation(adapter, "start"),
                ):
                    _validate_installed_host_backend(adapter)
                    model = (
                        ensure_preloaded_model(adapter.manifest, model_id)
                        if model_id
                        else verify_preloaded_model(adapter.manifest)
                    )
                    _start_and_verify_adapter(adapter)
                print(f"{args.application}: {adapter.status()} (model {model['id']} ready)")
            return 0
        if args.command == "install":
            authorize_command("install")
            install_record_path = Path("/var/lib/sunshinecloud/apps") / f"{args.application}.json"
            if install_record_path.is_symlink() or (
                install_record_path.exists() and not install_record_path.is_file()
            ):
                raise SunshineCloudError(f"installation record path is unsafe: {install_record_path}")
            if install_record_path.is_file() and args.backend is None:
                backend = _read_install_record(adapter).get("backend") or backend
            model_id = getattr(args, "model", None) or adapter.manifest.default_model
            command = ["install", args.application]
            if backend:
                command.extend(["--backend", backend])
            command.extend(["--model", model_id])
            with _operation_manager().run(
                args.application,
                "install",
                backend,
                command,
                precondition=lambda: _validate_operation(adapter, "install", backend),
                postcondition=lambda: _verify_operation(adapter, "install"),
            ) as log_path:
                print(f"Deployment log: {log_path}", file=sys.stderr)
                _validate_host_backend(adapter, backend)
                adapter.install(backend, defer_start=True)
                model = ensure_preloaded_model(adapter.manifest, model_id)
                if not _host_backend_start_is_deferred(adapter, backend):
                    _start_and_verify_adapter(adapter)
                    adapter.stop()
            print(f"{args.application}: installed (model {model['id']} ready)")
            return 0
        if args.command == "start":
            authorize_command("start")
            installed_backend = _read_install_record(adapter).get("backend")
            with _operation_manager().run(args.application, "start", installed_backend, ["start", args.application], precondition=lambda: _validate_operation(adapter, "start"), postcondition=lambda: _verify_operation(adapter, "start")):
                _validate_host_backend(adapter, installed_backend, require_gpu=True)
                verify_preloaded_model(adapter.manifest)
                _start_and_verify_adapter(adapter)
            print(f"{args.application}: started")
            return 0
        if args.command == "stop":
            authorize_command("stop")
            installed_backend = _read_install_record(adapter).get("backend")
            with _operation_manager().run(args.application, "stop", installed_backend, ["stop", args.application], precondition=lambda: _validate_operation(adapter, "stop"), postcondition=lambda: _verify_operation(adapter, "stop")):
                adapter.stop()
            print(f"{args.application}: stopped")
            return 0
        if args.command == "restart":
            authorize_command("restart")
            installed_backend = _read_install_record(adapter).get("backend")
            with _operation_manager().run(args.application, "restart", installed_backend, ["restart", args.application], precondition=lambda: _validate_operation(adapter, "restart"), postcondition=lambda: _verify_operation(adapter, "restart")):
                _validate_host_backend(adapter, installed_backend, require_gpu=True)
                verify_preloaded_model(adapter.manifest)
                adapter.restart()
            print(f"{args.application}: restarted")
            return 0
        if args.command == "status":
            authorize_command("status")
            print(adapter.status())
            return 0
        if args.command == "logs":
            authorize_command("logs")
            if args.operations and args.list_operations:
                parser.error("--operations and --list-operations cannot be used together")
            if args.operations or args.list_operations:
                print(read_operation_logs(args.application, args.lines, list_only=args.list_operations))
            else:
                print(adapter.logs(args.lines))
            return 0
        if args.command == "upgrade":
            authorize_command("upgrade")
            installed_backend = _read_install_record(adapter).get("backend")
            if args.backend is None:
                backend = installed_backend or backend
            with _operation_manager().run(args.application, "upgrade", backend, ["upgrade", args.application] + (["--backend", backend] if backend else []), precondition=lambda: _validate_operation(adapter, "upgrade", backend), postcondition=lambda: _verify_operation(adapter, "upgrade")) as log_path:
                print(f"Upgrade log: {log_path}", file=sys.stderr)
                _validate_host_backend(adapter, backend)
                was_running = (
                    adapter.installation_report().get("state") == "running"
                    if hasattr(adapter, "installation_report") else False
                )
                try:
                    selected_model = verify_preloaded_model(adapter.manifest)["id"]
                except SunshineCloudError:
                    selected_model = adapter.manifest.default_model
                adapter.upgrade(backend, defer_start=True)
                ensure_preloaded_model(adapter.manifest, selected_model)
                if not _host_backend_start_is_deferred(adapter, backend):
                    _start_and_verify_adapter(adapter)
                    if not was_running:
                        adapter.stop()
            print(f"{args.application}: upgraded")
            return 0
        if args.command == "reconfigure":
            authorize_command("reconfigure")
            with _operation_manager().run(args.application, "reconfigure", None, ["reconfigure", args.application], precondition=lambda: _validate_operation(adapter, "reconfigure"), postcondition=lambda: _verify_operation(adapter, "reconfigure")) as log_path:
                print(f"Reconfiguration log: {log_path}", file=sys.stderr)
                if not adapter.capabilities.service_reconfiguration:
                    raise UnsupportedApplicationError(
                        f"{args.application} does not support service reconfiguration"
                    )
                changed = adapter.reconfigure_service()
            if changed:
                print(f"{args.application}: service configuration synchronized")
            else:
                print(f"{args.application}: not installed; nothing to reconfigure")
            return 0
        if args.command == "uninstall":
            authorize_command("uninstall")
            uninstall_record_path = Path("/var/lib/sunshinecloud/apps") / f"{args.application}.json"
            if uninstall_record_path.is_symlink() or (
                uninstall_record_path.exists() and not uninstall_record_path.is_file()
            ):
                raise SunshineCloudError(f"installation record path is unsafe: {uninstall_record_path}")
            installed_backend = (
                _read_install_record(adapter).get("backend")
                if uninstall_record_path.is_file()
                else None
            )
            if args.purge_data:
                confirm = input(
                    f"Delete persistent data for {args.application}? Type {args.application} to confirm: "
                )
                if confirm != args.application:
                    print("uninstall cancelled", file=sys.stderr)
                    return 2
            with _operation_manager().run(args.application, "uninstall", installed_backend, ["uninstall", args.application] + (["--purge-data"] if args.purge_data else []), precondition=lambda: _validate_operation(adapter, "uninstall"), postcondition=lambda: _verify_operation(adapter, "uninstall")) as log_path:
                print(f"Uninstall log: {log_path}", file=sys.stderr)
                adapter.uninstall(args.purge_data)
                if args.purge_data:
                    release_model_reference(adapter.manifest)
            print(f"{args.application}: uninstalled")
            return 0
        if args.command == "health":
            authorize_command("health")
            return 0 if adapter.healthcheck() else 1
        return 2
    except (SunshineCloudError, UnsupportedApplicationError, NotInstalledError, ValueError) as exc:
        error_code = getattr(exc, "code", "invalid_argument")
        logger.error("[%s] %s", error_code, exc)
        return getattr(exc, "exit_code", 1)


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
        if adapter.capabilities.installation_report:
            report = adapter.installation_report()
            state = report["state"]
            issues = report["issues"]
        else:
            state = "healthy" if adapter.healthcheck() else "unhealthy"
            issues = [] if state == "healthy" else [adapter.status()]
        print(f"{manifest.id}: {state}")
        if state in ("incomplete", "unhealthy"):
            failed = True
        record_path = Path("/var/lib/sunshinecloud/apps") / f"{manifest.id}.json"
        if record_path.is_file():
            try:
                model = verify_preloaded_model(manifest)
                print(f"  Preloaded model: {model['id']} ({model['state']})")
            except SunshineCloudError as exc:
                print(f"  Preloaded model: missing or invalid ({exc})")
                failed = True
        else:
            print("  Preloaded model: not installed")
        for issue in issues:
            print(f"  {issue}")
        record_loader = getattr(adapter, "_installation_record", None)
        if record_loader is None:
            record = None
        else:
            try:
                record = record_loader()
            except SunshineCloudError as exc:
                record = None
                print(f"  GPU runtime diagnostic: unavailable ({exc})")
        if record and record.get("backend") in ("cuda-12.6", "cuda-12.8", "cuda-13.0"):
            if not gpu.get("gpu_present"):
                print("  CUDA runtime: skipped (no NVIDIA GPU visible; real-device test deferred)")
                continue
            try:
                host_result = validate_cuda_backend_host(
                    record.get("backend"), gpu,
                    manifest.pytorch.get(record.get("backend")),
                    manifest.multi_gpu_policy,
                )
                for warning in host_result.get("warnings", []):
                    print(f"  CUDA hardware compatibility warning: {warning}")
            except SunshineCloudError as exc:
                print(f"  CUDA hardware compatibility: unsupported ({exc})")
                failed = True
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
                failed = True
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
    if os.geteuid() == 0:
        print("application processes must not run as root", file=sys.stderr)
        return 1
    try:
        current_user = pwd.getpwuid(os.geteuid()).pw_name
    except KeyError:
        print("current application user is not registered", file=sys.stderr)
        return 1
    if current_user != manifest.user:
        print(
            f"{manifest.name} must run as {manifest.user}, not {current_user}",
            file=sys.stderr,
        )
        return 1
    try:
        verify_preloaded_model(manifest)
        _validate_installed_host_backend(adapter, require_gpu=True)
    except SunshineCloudError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    replacements = {
        "application": manifest.application_path,
        "environment": manifest.environment_path,
        "data": manifest.data_path,
    }
    command = [
        token.format_map(replacements)
        for token in adapter.launch_command
    ]
    executable = command[0]
    if (("/" in executable and not Path(executable).is_file())
            or ("/" not in executable and shutil.which(executable) is None)):
        print(f"application launch executable is missing: {executable}", file=sys.stderr)
        return 1
    working_directory = Path(manifest.application_path)
    if not working_directory.is_dir():
        print(f"application working directory is missing: {working_directory}", file=sys.stderr)
        return 1
    env = os.environ.copy()
    for name, setting in manifest.launch_environment:
        env[name] = setting.format_map(replacements)
    try:
        os.chdir(working_directory)
        os.execvpe(executable, command, env)
    except OSError as exc:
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
            "usage: sunshinecloud-admin {install|upgrade|reconfigure|uninstall|launch|init-runtime} [arguments]",
            file=sys.stderr,
        )
        return 2
    return application_lifecycle(args)
