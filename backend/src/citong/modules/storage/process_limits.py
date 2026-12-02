"""Hard memory bound for the isolated decoder, never the API process.

Windows structures follow Microsoft JOBOBJECT_EXTENDED_LIMIT_INFORMATION and
PROCESS_MEMORY_COUNTERS_EX. An unavailable limit is an error, not a fallback to
an unlimited decoder. POSIX uses RLIMIT_AS; measured on each target separately.
"""

import os
import sys

_job = None


def apply_memory_limit(limit):
    global _job
    if type(limit) is not int or not 64 * 1024 * 1024 <= limit <= 512 * 1024 * 1024:
        raise ValueError("IMAGE_MEMORY_LIMIT_INVALID")
    if os.name != "nt":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        return "posix_rlimit_as"
    import ctypes as c
    from ctypes import wintypes as w

    class Basic(c.Structure):
        _fields_ = [
            ("per_process_time", c.c_longlong),
            ("per_job_time", c.c_longlong),
            ("flags", w.DWORD),
            ("min_working_set", c.c_size_t),
            ("max_working_set", c.c_size_t),
            ("active_processes", w.DWORD),
            ("affinity", c.c_size_t),
            ("priority", w.DWORD),
            ("scheduling", w.DWORD),
        ]

    class IO(c.Structure):
        _fields_ = [(f"counter_{i}", c.c_ulonglong) for i in range(6)]

    class Extended(c.Structure):
        _fields_ = [
            ("basic", Basic),
            ("io", IO),
            ("process_memory", c.c_size_t),
            ("job_memory", c.c_size_t),
            ("peak_process_memory", c.c_size_t),
            ("peak_job_memory", c.c_size_t),
        ]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.SetInformationJobObject.restype = w.BOOL
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.AssignProcessToJobObject.restype = w.BOOL
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise RuntimeError("IMAGE_MEMORY_LIMIT_UNAVAILABLE")
    limits = Extended()
    limits.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.process_memory = limit
    if not kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)) or not (
        kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
    ):
        kernel.CloseHandle(job)
        raise RuntimeError("IMAGE_MEMORY_LIMIT_UNAVAILABLE")
    _job = job  # Keep the bound alive until this worker exits.
    return "windows_job_process_commit"


def memory_metrics():
    if os.name != "nt":
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {"peak_working_set_bytes": peak if sys.platform == "darwin" else peak * 1024}
    import ctypes as c
    from ctypes import wintypes as w

    class Counters(c.Structure):
        _fields_ = [("cb", w.DWORD), ("page_faults", w.DWORD)] + [
            (name, c.c_size_t)
            for name in (
                "peak_working",
                "working",
                "peak_paged",
                "paged",
                "peak_nonpaged",
                "nonpaged",
                "pagefile",
                "peak_pagefile",
                "private",
            )
        ]

    kernel = c.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = w.HANDLE
    psapi = c.WinDLL("psapi")
    psapi.GetProcessMemoryInfo.argtypes = [w.HANDLE, c.c_void_p, w.DWORD]
    psapi.GetProcessMemoryInfo.restype = w.BOOL
    counts = Counters()
    counts.cb = c.sizeof(counts)
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), c.byref(counts), counts.cb):
        raise RuntimeError("IMAGE_MEMORY_METRIC_UNAVAILABLE")
    return {
        "peak_working_set_bytes": counts.peak_working,
        "peak_commit_bytes": counts.peak_pagefile,
        "current_private_bytes": counts.private,
    }
