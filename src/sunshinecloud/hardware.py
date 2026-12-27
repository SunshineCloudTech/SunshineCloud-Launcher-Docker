import json
import logging
import shutil
import subprocess
from pathlib import Path

from .errors import SunshineCloudError


def nvidia_status() -> dict:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return {
            "gpu_present": False, "nvidia_smi": False,
            "driver_version": None, "gpus": [],
        }
    try:
        result = subprocess.run(
            [smi, "--query-gpu=name,driver_version,memory.total,compute_cap", "--format=csv,noheader"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "gpu_present": False, "nvidia_smi": True,
            "driver_version": None, "gpus": [], "error": str(exc),
        }
    if result.returncode:
        return {
            "gpu_present": False, "nvidia_smi": True,
            "driver_version": None, "gpus": [],
            "error": (result.stderr or result.stdout).strip(),
        }
    gpus = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    driver = None
    compute_capabilities = []
    for line in gpus:
        fields = [item.strip() for item in line.split(",")]
        if len(fields) >= 2 and driver is None:
            driver = fields[1]
        if len(fields) >= 4:
            compute_capabilities.append(fields[3])
    return {
        "gpu_present": bool(gpus), "nvidia_smi": True,
        "driver_version": driver,
        "compute_capability": compute_capabilities[0] if compute_capabilities else None,
        "compute_capabilities": compute_capabilities,
        "gpus": gpus,
    }


CUDA_DRIVER_COMPATIBILITY_FLOORS = {
    # NVIDIA CUDA minor-version compatibility floors for Linux.
    "cuda-12.6": (525, 60, 13),
    "cuda-12.8": (525, 60, 13),
    "cuda-13.0": (580, 0, 0),
}
CUDA_DRIVER_RECOMMENDED = {
    # Full Toolkit release drivers (CUDA 12.6 Update 3, 12.8 Update 1, 13.0 GA).
    "cuda-12.6": (560, 35, 5),
    "cuda-12.8": (570, 124, 6),
    "cuda-13.0": (580, 65, 6),
}
CUDA_MINIMUM_COMPUTE_CAPABILITY = {
    # The PyTorch wheel architecture matrix is separately checked in CI.
    "cuda-12.6": (6, 0),
    "cuda-12.8": (6, 0),
    "cuda-13.0": (7, 5),
}
SUPPORTED_BACKENDS = ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0")


def _version_tuple(value: str, *, label: str, backend: str) -> tuple[int, int, int]:
    try:
        parts = str(value).split(".")
        if not 2 <= len(parts) <= 4 or any(not part.isdecimal() for part in parts):
            raise ValueError("invalid version")
        numbers = [int(part) for part in parts[:3]]
        return tuple((numbers + [0, 0, 0])[:3])
    except ValueError as exc:
        raise SunshineCloudError(
            f"cannot determine NVIDIA {label} for {backend}: {value!r}"
        ) from exc


def _version_text(version: tuple[int, ...]) -> str:
    if len(version) == 2:
        return f"{version[0]}.{version[1]}"
    if version[1] == 0 and version[2] == 0:
        return str(version[0])
    return f"{version[0]}.{version[1]}.{version[2]:02d}"


def validate_backend(backend: str) -> dict:
    """Validate the requested software backend, not the build host's hardware."""
    if backend not in SUPPORTED_BACKENDS:
        raise SunshineCloudError(f"unsupported backend: {backend}")
    # GPU access is intentionally deferred until the application runs. Image
    # builds and CI runners commonly have no NVIDIA device or driver mounted.
    return {"backend": backend, "gpu": None}


def validate_cuda_backend_host(backend: str, status: dict) -> dict:
    """Validate CUDA driver compatibility and every visible GPU's architecture.

    NVIDIA's minor-version compatibility floor and the recommended full Toolkit
    driver are intentionally separate. A driver between those values is allowed
    with a warning; below the compatibility floor is rejected. All visible GPUs
    must satisfy the selected wheel architecture policy.
    """
    if backend not in SUPPORTED_BACKENDS:
        raise SunshineCloudError(f"unsupported backend: {backend}")
    if backend == "cpu":
        return {"backend": backend, "status": "not-applicable"}
    if not status.get("gpu_present"):
        return {
            "backend": backend,
            "status": "deferred",
            "reason": "no NVIDIA GPU is visible; software installation/import checks may continue",
        }

    driver_text = status.get("driver_version")
    driver = _version_tuple(driver_text, label="driver version", backend=backend)
    minimum_driver = CUDA_DRIVER_COMPATIBILITY_FLOORS[backend]
    recommended_driver = CUDA_DRIVER_RECOMMENDED[backend]
    if driver < minimum_driver:
        raise SunshineCloudError(
            f"{backend} requires NVIDIA driver {_version_text(minimum_driver)} or newer "
            f"for CUDA minor-version compatibility; detected {driver_text}"
        )

    warnings = []
    if driver < recommended_driver:
        warning = (
            f"{backend} is above the CUDA minor-compatibility floor "
            f"{_version_text(minimum_driver)}, but NVIDIA driver "
            f"{_version_text(recommended_driver)} or newer is recommended for the full "
            f"Toolkit release; detected {driver_text}"
        )
        warnings.append(warning)
        logging.getLogger("sunshinecloud.hardware").warning(warning)

    minimum_capability = CUDA_MINIMUM_COMPUTE_CAPABILITY[backend]
    capabilities = status.get("compute_capabilities") or (
        [status.get("compute_capability")] if status.get("compute_capability") else []
    )
    if not capabilities:
        raise SunshineCloudError(
            f"cannot determine NVIDIA compute capability for {backend}"
        )
    for capability in capabilities:
        try:
            major, minor = (int(part) for part in str(capability).split(".", 1))
        except (TypeError, ValueError) as exc:
            raise SunshineCloudError(
                f"invalid NVIDIA compute capability reported by nvidia-smi: {capability!r}"
            ) from exc
        if (major, minor) < minimum_capability:
            if minimum_capability == (7, 5):
                policy = "Turing (compute capability 7.5) or newer"
            else:
                policy = "Pascal (compute capability 6.0) or newer"
            raise SunshineCloudError(
                f"{backend} requires {policy}; detected GPU capability {capability}"
            )

    return {
        "backend": backend,
        "status": "compatible",
        "driver_version": driver_text,
        "minimum_driver": _version_text(minimum_driver),
        "recommended_driver": _version_text(recommended_driver),
        "minimum_compute_capability": _version_text(minimum_capability),
        "compute_capabilities": [str(item) for item in capabilities],
        "warnings": warnings,
    }

def cuda_runtime_status(python: str | Path) -> dict:
    """Run a real CUDA tensor smoke test inside an installed application environment."""
    script = (
        "import json, torch\n"
        "result = {'available': False, 'torch_version': torch.__version__, "
        "'cuda_runtime': torch.version.cuda}\n"
        "try:\n"
        "    if not torch.cuda.is_available():\n"
        "        raise RuntimeError('PyTorch cannot access a CUDA device')\n"
        "    device = torch.device('cuda:0')\n"
        "    left = torch.tensor([[1.0, 2.0], [3.0, 4.0]], device=device)\n"
        "    right = torch.tensor([[5.0, 6.0], [7.0, 8.0]], device=device)\n"
        "    actual = left @ right\n"
        "    torch.cuda.synchronize(device)\n"
        "    expected = torch.tensor([[19.0, 22.0], [43.0, 50.0]], device=device)\n"
        "    if not torch.equal(actual, expected):\n"
        "        raise RuntimeError('CUDA tensor operation returned an unexpected result')\n"
        "    props = torch.cuda.get_device_properties(device)\n"
        "    result.update({'available': True, 'device_name': props.name, "
        "'compute_capability': f'{props.major}.{props.minor}'})\n"
        "except Exception as exc:\n"
        "    result['error'] = f'{type(exc).__name__}: {exc}'\n"
        "print(json.dumps(result))\n"
        "raise SystemExit(0 if result['available'] else 1)\n"
    )
    try:
        completed = subprocess.run(
            [str(python), "-c", script],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": str(exc)}
    output = completed.stdout.strip().splitlines()
    if output:
        try:
            result = json.loads(output[-1])
            if isinstance(result, dict):
                if completed.returncode and "error" not in result:
                    result["error"] = completed.stderr.strip() or "CUDA smoke test failed"
                return result
        except json.JSONDecodeError:
            pass
    return {
        "available": False,
        "error": completed.stderr.strip() or completed.stdout.strip()
        or f"CUDA smoke test exited with status {completed.returncode}",
    }
