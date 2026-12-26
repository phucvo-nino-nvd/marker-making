"""One explicitly granted GPU, selected by full UUID, or CPU.

The server operator chooses the allocation, never the HTTP payload or an idle
ordinal. The lease directory is shared by the independent CUDA experiments.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import atexit
import ctypes as ct
import fcntl
import os
from pathlib import Path
import re
import subprocess

UUID = re.compile(r"GPU-[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


class DeviceUnavailable(RuntimeError):
    pass


def configured():
    uuid = os.environ.get("IU_CUDA_UUID","")
    return uuid if (os.environ.get("IU_CUDA") == "1" and UUID.fullmatch(uuid)
                    and os.environ.get("CUDA_VISIBLE_DEVICES")==uuid
                    and os.environ.get("IU_CUDA_GATES")) else None


class _Util(ct.Structure):
    _fields_=[("gpu",ct.c_uint),("memory",ct.c_uint)]


class _Memory(ct.Structure):
    _fields_=[("total",ct.c_uint64),("free",ct.c_uint64),("used",ct.c_uint64)]


def _check(code):
    if code:
        raise OSError(f"NVML {code}")


@lru_cache(maxsize=1)
def _nvml(pid):
    # Keep the management library local to the process. No CUDA context
    # or device memory is acquired while checking eligibility.
    lib=ct.CDLL("libnvidia-ml.so.1")
    _check(lib.nvmlInit_v2())
    atexit.register(lib.nvmlShutdown)
    return lib


@lru_cache(maxsize=4)
def _identity(pid,uuid):
    lib=_nvml(pid)
    device=ct.c_void_p()
    _check(lib.nvmlDeviceGetHandleByUUID(uuid.encode(),ct.byref(device)))
    identity=ct.create_string_buffer(128)
    _check(lib.nvmlDeviceGetUUID(device,identity,len(identity)))
    name=ct.create_string_buffer(128)
    _check(lib.nvmlDeviceGetName(device,name,len(name)))
    index,major,minor=ct.c_uint(),ct.c_int(),ct.c_int()
    _check(lib.nvmlDeviceGetIndex(device,ct.byref(index)))
    _check(lib.nvmlDeviceGetCudaComputeCapability(device,ct.byref(major),ct.byref(minor)))
    if identity.value!=uuid.encode() or major.value!=8:
        raise DeviceUnavailable("Sai UUID hoặc kiến trúc GPU.")
    return lib,device,dict(uuid=uuid,index=index.value,name=name.value.decode(),
                           capability=f"{major.value}.{minor.value}")


def _probe(uuid,max_util=None):
    lib,device,info=_identity(os.getpid(),uuid)
    util,memory=_Util(),_Memory()
    _check(lib.nvmlDeviceGetUtilizationRates(device,ct.byref(util)))
    if max_util is not None and util.gpu>max_util:
        raise DeviceUnavailable(f"GPU {info['index']} đang bận.")
    _check(lib.nvmlDeviceGetMemoryInfo(device,ct.byref(memory)))
    return dict(**info,util_pct=float(util.gpu),free_mib=memory.free//2**20,used_mib=memory.used//2**20)


def verify(uuid, *, max_util=None):
    if not isinstance(uuid,str) or not UUID.fullmatch(uuid):
        raise DeviceUnavailable("Cần UUID đầy đủ cho một GPU đã được cấp.")
    try:
        return _probe(uuid,max_util)
    except (AttributeError, OSError, UnicodeError):
        pass
    try:
        result = subprocess.run(["nvidia-smi","-i",uuid,
                "--query-gpu=uuid,index,name,utilization.gpu,memory.free,memory.used,compute_cap",
                "--format=csv,noheader,nounits"], capture_output=True,text=True,check=True,timeout=5)
        ident,index,name,util,free,used,cap = [t.strip() for t in result.stdout.split(",")]
        if ident != uuid or not cap.startswith("8."):
            raise DeviceUnavailable("Sai UUID hoặc kiến trúc GPU.")
        return dict(uuid=uuid,index=int(index),name=name,util_pct=float(util),
                    free_mib=int(free),used_mib=int(used),capability=cap)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise DeviceUnavailable("Không thể kiểm tra GPU đã cấp.") from exc


@contextmanager
def lease(*, max_util=70, min_free_mib=2048):
    uuid = configured()
    if not uuid:
        raise DeviceUnavailable("Chưa cấu hình GPU theo UUID.")
    root = Path(os.environ["IU_CUDA_GATES"])/uuid
    try:
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        handle = (root/"0").open("a+b")
    except OSError as exc:
        raise DeviceUnavailable("Không mở được khóa GPU.") from exc
    with handle:
        try:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise DeviceUnavailable("Một tiến trình khác đang giữ GPU.") from exc
        state = verify(uuid,max_util=max_util)
        if state["util_pct"]>max_util or state["free_mib"]<min_free_mib:
            raise DeviceUnavailable(f"GPU {state['index']} đang bận hoặc thiếu bộ nhớ.")
        yield state
