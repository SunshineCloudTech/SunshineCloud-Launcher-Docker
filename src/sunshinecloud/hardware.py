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
            [smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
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
    if gpus:
        fields = gpus[0].split(",")
        if len(fields) >= 2:
            driver = fields[1].strip()
    return {
        "gpu_present": bool(gpus), "nvidia_smi": True,
        "driver_version": driver, "gpus": gpus,
    }


def validate_backend(backend: str) -> dict:
    """Validate the requested software backend, not the build host's hardware."""
    if backend not in ("cpu", "cuda-12.6", "cuda-12.8", "cuda-13.2"):
        raise SunshineCloudError(f"unsupported backend: {backend}")
    # GPU access is intentionally deferred until the application runs. Image
    # builds and CI runners commonly have no NVIDIA device or driver mounted.
    return {"backend": backend, "gpu": None}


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
