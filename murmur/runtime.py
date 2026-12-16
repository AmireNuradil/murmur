"""Engines Murmur downloads only when a module needs them, so the installer itself stays small.

- cuda:   NVIDIA's cuBLAS and CUDA runtime, for speech recognition on an NVIDIA graphics card. Taken from
          NVIDIA's own packages on PyPI (about 530 MB), checked against their published SHA-256.
- ollama: the model server behind the AI cleanup and Ask Murmur. Only the files this PC can use are read
          out of Ollama's official release on GitHub (about 30 MB without a graphics card, about 470 MB
          with one, instead of the whole 1.7 GB; the big cuBLAS files are shared with the speech engine).

Both land in Murmur's data folder (runtime/), never in Program Files, and nothing is installed system-wide.
A PC that already has Ollama or the CUDA files uses those and downloads nothing.
"""
import hashlib
import logging
import os
import shutil
import zipfile

import requests

from .config import DATA

log = logging.getLogger(__name__)


def use_windows_certificates():
    """Check download servers against Windows' own certificate store, like browsers and pip do. Antivirus
    and company networks that inspect secure connections add their certificate there; Python's built-in
    list doesn't have it, and downloads would fail with "self-signed certificate in chain"."""
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception as e:
        log.debug("Windows certificate store not used: %s", e)


use_windows_certificates()

RUNTIME = os.path.join(DATA, "runtime")
CUDA_DIR = os.path.join(DATA, "cuda")                       # stt.py looks here first
CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll")
CUDA_WHEELS = (("nvidia-cublas-cu12", "12.9.1.4"), ("nvidia-cuda-runtime-cu12", "12.9.79"))
OLLAMA_VERSION = "v0.40.22"
OLLAMA_ZIP = f"https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}/ollama-windows-amd64.zip"
OLLAMA_DIR = os.path.join(RUNTIME, "ollama")
UA = {"User-Agent": "Murmur"}


# ---------------------------------------------------------------------------------------------- finding
def ollama_exe():
    """Murmur's own Ollama if it downloaded one, else an installed Ollama, else None."""
    for exe in (os.path.join(OLLAMA_DIR, "ollama.exe"), shutil.which("ollama"),
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")):
        if exe and os.path.exists(exe):
            return exe
    return None


def has_cuda():
    from .stt import _own_cuda_copy                         # also copies them from an installed Ollama
    if _own_cuda_copy():
        return True
    import site
    roots = list(site.getsitepackages())
    return any(os.path.exists(os.path.join(r, "nvidia", "cublas", "bin", "cublasLt64_12.dll")) for r in roots)


def has_nvidia():
    from .modules import hardware
    return bool(hardware().get("gpu"))


# ---------------------------------------------------------------------------------------------- reading
class HttpFile:
    """A read-only, seekable file over HTTP range requests, so zipfile can read single members out of a
    big archive without downloading all of it. Reads ahead in big blocks (members are read in order)."""
    BLOCK = 8 << 20

    def __init__(self, url, session=None):
        self.s = session or requests.Session()
        r = self.s.head(url, allow_redirects=True, headers=UA, timeout=30)
        r.raise_for_status()
        self.url, self.size, self.pos = r.url, int(r.headers["Content-Length"]), 0
        self._buf, self._at = b"", 0
        self.fetched = 0

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        n = min(n, self.size - self.pos)
        if n <= 0:
            return b""
        if not (self._at <= self.pos and self.pos + n <= self._at + len(self._buf)):
            want = max(n, self.BLOCK)
            end = min(self.size, self.pos + want) - 1
            r = self.s.get(self.url, headers={**UA, "Range": f"bytes={self.pos}-{end}"}, timeout=60)
            r.raise_for_status()
            if r.status_code != 206:
                raise IOError("the server doesn't support partial downloads")
            self._buf, self._at = r.content, self.pos
            self.fetched += len(self._buf)
        i = self.pos - self._at
        out = self._buf[i:i + n]
        self.pos += len(out)
        return out


def _copy_member(z, info, dest, progress, base):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    done = 0
    with z.open(info) as src, open(dest + ".part", "wb") as out:      # zipfile checks each file's CRC
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            progress(base + done)
    os.replace(dest + ".part", dest)
    return done


def _link_or_copy(src, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.exists(dest):
        return
    try:
        os.link(src, dest)                                   # same disk: no extra space
    except OSError:
        shutil.copy2(src, dest)


# ---------------------------------------------------------------------------------------------- cuda
def cuda_plan():
    """[(url, sha256, size)] of NVIDIA's wheels, from PyPI."""
    out = []
    for pkg, ver in CUDA_WHEELS:
        info = requests.get(f"https://pypi.org/pypi/{pkg}/{ver}/json", headers=UA, timeout=30).json()
        f = next(f for f in info["urls"] if f["filename"].endswith("win_amd64.whl"))
        out.append((f["url"], f["digests"]["sha256"], f["size"]))
    return out


def get_cuda(progress=lambda done, total: None):
    """Download NVIDIA's cuBLAS + CUDA runtime into data/cuda. Wheels are verified before use."""
    if all(os.path.exists(os.path.join(CUDA_DIR, f)) for f in CUDA_DLLS):
        return CUDA_DIR
    plan = cuda_plan()
    total = sum(s for _, _, s in plan)
    tmp = os.path.join(RUNTIME, "download")
    os.makedirs(tmp, exist_ok=True)
    base = 0
    for url, sha, size in plan:
        path = os.path.join(tmp, url.rsplit("/", 1)[-1])
        h = hashlib.sha256()
        with requests.get(url, stream=True, headers=UA, timeout=60) as r, open(path, "wb") as f:
            r.raise_for_status()
            got = 0
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                progress(base + got, total)
        if h.hexdigest() != sha:
            os.remove(path)
            raise RuntimeError("The NVIDIA download didn't match its checksum. Try again.")
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                name = info.filename.rsplit("/", 1)[-1]
                if name in CUDA_DLLS:
                    _copy_member(z, info, os.path.join(CUDA_DIR, name), lambda d: None, 0)
        os.remove(path)
        base += size
    missing = [f for f in CUDA_DLLS if not os.path.exists(os.path.join(CUDA_DIR, f))]
    if missing:
        raise RuntimeError("The NVIDIA download was missing " + ", ".join(missing))
    log.info("CUDA runtime ready in %s", CUDA_DIR)
    return CUDA_DIR


# ---------------------------------------------------------------------------------------------- ollama
def ollama_members(names, gpu):
    """Which files of Ollama's release this PC needs: the server, its CPU backends, and the CUDA 12 backend
    on an NVIDIA PC (minus cuBLAS / runtime, which come from data/cuda). No CUDA 13, ROCm or Vulkan."""
    keep = []
    for n in names:
        if n.endswith("/"):
            continue
        low = n.lower()
        if low == "ollama.exe":
            keep.append(n)
        elif low.startswith("lib/ollama/") and low.count("/") == 2:
            keep.append(n)                                    # ggml-base, ggml-cpu-*, licences
        elif gpu and low.startswith("lib/ollama/cuda_v12/") and low.rsplit("/", 1)[-1] not in {d.lower() for d in CUDA_DLLS}:
            keep.append(n)
    return keep


def get_ollama(progress=lambda done, total: None, gpu=None):
    """Murmur's own copy of Ollama (its private server only; your own Ollama, if any, is untouched)."""
    exe = os.path.join(OLLAMA_DIR, "ollama.exe")
    if os.path.exists(exe):
        return exe
    gpu = has_nvidia() if gpu is None else gpu
    if gpu and not all(os.path.exists(os.path.join(CUDA_DIR, f)) for f in CUDA_DLLS):
        raise RuntimeError("get_cuda() first: Ollama's graphics card backend shares its files")
    z = zipfile.ZipFile(HttpFile(OLLAMA_ZIP))
    infos = [z.getinfo(n) for n in ollama_members(z.namelist(), gpu)]
    total = sum(i.file_size for i in infos)
    stage = OLLAMA_DIR + ".part"
    shutil.rmtree(stage, ignore_errors=True)
    done = 0
    for info in infos:
        done += _copy_member(z, info, os.path.join(stage, *info.filename.split("/")), lambda d: progress(d, total), done)
    if gpu:
        for f in CUDA_DLLS:
            _link_or_copy(os.path.join(CUDA_DIR, f), os.path.join(stage, "lib", "ollama", "cuda_v12", f))
    if os.path.exists(OLLAMA_DIR):
        shutil.rmtree(OLLAMA_DIR)
    os.replace(stage, OLLAMA_DIR)
    log.info("Ollama %s ready (%d files, %.0f MB)", OLLAMA_VERSION, len(infos), total / 1e6)
    return exe
