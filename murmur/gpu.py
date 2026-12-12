"""Free GPU memory, read straight from the NVIDIA driver (NVML). ~1 ms, no extra packages."""
import ctypes
import logging
import os
import threading

log = logging.getLogger("murmur.gpu")
_lock = threading.Lock()
_nvml = None
_handle = None
_failed = False


class _Mem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


def _init():
    global _nvml, _handle, _failed
    if _nvml is not None or _failed:
        return _nvml is not None
    for path in ("nvml.dll", os.path.expandvars(r"%ProgramFiles%\NVIDIA Corporation\NVSMI\nvml.dll")):
        try:
            lib = ctypes.WinDLL(path)
            if lib.nvmlInit_v2() != 0:
                continue
            h = ctypes.c_void_p()
            if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
                continue
            _nvml, _handle = lib, h
            return True
        except Exception:
            continue
    _failed = True
    log.info("NVML not available; GPU memory checks disabled")
    return False


def free_mb():
    """Free VRAM in MiB on GPU 0, or None if it can't be read."""
    with _lock:
        if not _init():
            return None
        m = _Mem()
        if _nvml.nvmlDeviceGetMemoryInfo(_handle, ctypes.byref(m)) != 0:
            return None
        return m.free // (1024 * 1024)
