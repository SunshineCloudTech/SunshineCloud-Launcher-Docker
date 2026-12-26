import json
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


def validate_backend(backend: str) -> dict:
    """Validate the requested software backend, not the build host's hardware."""
    if backend not in ("cpu", "cuda-12.1", "cuda-12.6", "cuda-12.8", "cuda-13.0", "cuda-13.2"):
        raise SunshineCloudError(f"unsupported backend: {backend}")
    # GPU access is intentionally deferred until the application runs. Image
    # builds and CI runners commonly have no NVIDIA device or driver mounted.
    return {"backend": backend, "gpu": None}


def validate_cuda_backend_host(backend: str, status: dict) -> None:
    """Enforce the NVIDIA driver floor required by each selected CUDA runtime.

    CUDA 12.1 requires Linux driver 525.60.13 or newer. CUDA 13.x has
    additional architecture floors because those wheel builds dropped older
    GPU targets. A CPU-only CI runner is allowed to validate software packages;
    host checks are applied only when an NVIDIA GPU is actually visible.
    """
    minimum_driver = {
        "cuda-12.1": (525, 60, 13),
        "cuda-12.6": (560, 35, 5),
        "cuda-13.0": (580, 65, 6),
        "cuda-13.2": (595, 45, 4),
    }.get(backend)
    if minimum_driver is None or not status.get("gpu_present"):
        return
    driver_text = status.get("driver_version")
    try:
        parts = str(driver_text).split(".")
        if not 2 <= len(parts) <= 4 or any(not part.isdecimal() for part in parts):
            raise ValueError("invalid NVIDIA driver version")
        driver = tuple(int(part) for part in parts[:3])
        driver = (*driver, *(0 for _ in range(3 - len(driver))))
    except ValueError as exc:
        raise SunshineCloudError(
            f"cannot determine NVIDIA driver version for {backend}: {driver_text!r}"
        ) from exc
    if driver < minimum_driver:
        minimum_driver_text = (
            f"{minimum_driver[0]}.{minimum_driver[1]}.{minimum_driver[2]:02d}"
        )
        raise SunshineCloudError(
            f"{backend} requires NVIDIA driver {minimum_driver_text} or newer; detected {driver_text}"
        )
    if backend not in ("cuda-13.0", "cuda-13.2"):
        return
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
        if (major, minor) < (7, 5):
            raise SunshineCloudError(
                f"{backend} requires Turing (compute capability 7.5) or newer; "
                f"detected GPU capability {capability}"
            )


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
