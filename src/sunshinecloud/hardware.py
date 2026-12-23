import shutil
import subprocess

from .errors import SunshineCloudError


def nvidia_status() -> dict:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return {"gpu_present": False, "nvidia_smi": False, "driver_version": None, "gpus": []}
    try:
        result = subprocess.run(
            [smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise SunshineCloudError(f"nvidia-smi failed: {exc.stdout.strip()}")
    gpus = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    driver = None
    if gpus:
        try:
            fields = gpus[0].split(",")
            if len(fields) >= 2:
                driver = fields[1].strip()
        except IndexError:
            pass
    return {"gpu_present": bool(gpus), "nvidia_smi": True, "driver_version": driver, "gpus": gpus}


def validate_backend(backend: str) -> dict:
    if backend == "cpu":
        return {"backend": "cpu", "gpu": nvidia_status()}
    if backend != "cuda-12.8":
        raise SunshineCloudError(f"unsupported backend: {backend}")
    status = nvidia_status()
    if not status["nvidia_smi"]:
        raise SunshineCloudError(
            "CUDA mode requires a preinstalled NVIDIA driver and a working nvidia-smi. "
            "SunshineCloud does not install or modify NVIDIA drivers."
        )
    if not status["gpu_present"]:
        raise SunshineCloudError("CUDA mode requested, but no NVIDIA GPU was detected.")
    return {"backend": backend, "gpu": status}
