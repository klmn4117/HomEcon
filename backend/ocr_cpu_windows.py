"""Keep a Windows OCR worker on faster cores on hybrid CPUs when possible."""

import struct
import sys


def _performance_mask(cpu_sets: bytes, allowed: int, threads: int) -> int:
    by_class: dict[int, dict[int, int]] = {}
    offset = 0
    while offset + 8 <= len(cpu_sets):
        size, kind = struct.unpack_from("<II", cpu_sets, offset)
        if size < 8 or offset + size > len(cpu_sets):
            return 0
        if kind == 0 and size >= 20:
            _, group, logical, core, _, _, performance = struct.unpack_from(
                "<IHBBBBB", cpu_sets, offset + 8
            )
            # Record all performance classes to distinguish hybrid systems.
            cores = by_class.setdefault(performance, {})
            if group == 0 and allowed & (1 << logical):
                cores.setdefault(core, 1 << logical)
        offset += size
    if len(by_class) < 2:
        return 0
    fast_cores = by_class[max(by_class)]
    if len(fast_cores) < threads:
        return 0
    # Allow the scheduler to move the OCR threads between distinct fast cores.
    return sum(fast_cores.values())


def prefer_performance_cores(threads: int) -> None:
    """Best effort; never change affinity of the server, or on non-hybrid CPUs."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.GetCurrentProcess.restype = wintypes.HANDLE
        # Do not change processor groups on large workstations.
        api.GetActiveProcessorGroupCount.restype = wintypes.WORD
        if api.GetActiveProcessorGroupCount() != 1:
            return
        process = api.GetCurrentProcess()
        api.GetProcessAffinityMask.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.POINTER(ctypes.c_size_t),
        )
        current, system = ctypes.c_size_t(), ctypes.c_size_t()
        if not api.GetProcessAffinityMask(process, ctypes.byref(current), ctypes.byref(system)):
            return
        get_sets = api.GetSystemCpuSetInformation
        get_sets.argtypes = (
            ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
            wintypes.HANDLE, wintypes.ULONG,
        )
        size = wintypes.ULONG()
        get_sets(None, 0, ctypes.byref(size), None, 0)
        if not size.value or size.value > 1_048_576:
            return
        buf = ctypes.create_string_buffer(size.value)
        if not get_sets(buf, size.value, ctypes.byref(size), None, 0):
            return
        mask = _performance_mask(buf.raw[:size.value], current.value, threads)
        if mask and mask != current.value:
            api.SetProcessAffinityMask.argtypes = (wintypes.HANDLE, ctypes.c_size_t)
            api.SetProcessAffinityMask(process, mask)
    except (AttributeError, OSError, ValueError, struct.error):
        # Older Windows or restricted processes retain their existing scheduling.
        return
