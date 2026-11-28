"""Windows: xin chạy hết tốc lực, và đếm số nhân mạnh của CPU.

Vì sao cần: Windows 11 coi tiến trình không có cửa sổ đang được chọn là việc nền, giảm xung và dồn sang nhân tiết kiệm.
Đo ngày 2026-11-28 trên i7-13700H: bộ đọc tiếng Việt chạy như app nền mất 1.1-1.6 giây để sinh 1 giây tiếng
(không kịp thời gian thực); sau khi gọi `high_qos()` còn 0.40-0.67 giây.
"""
from __future__ import annotations

import ctypes
import os
import sys


def high_qos(priority: bool = True) -> bool:
    """Tắt hãm tốc (EcoQoS) cho tiến trình này; `priority` = thêm mức ưu tiên trên bình thường. Trả về True nếu được."""
    if sys.platform != "win32":
        return False
    from ctypes import wintypes

    class PowerThrottling(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        h = k32.GetCurrentProcess()
        st = PowerThrottling(1, 1, 0)          # ControlMask = EXECUTION_SPEED, StateMask = 0 -> không hãm
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        ok = bool(k32.SetProcessInformation(h, 4, ctypes.byref(st), ctypes.sizeof(st)))     # 4 = ProcessPowerThrottling
        if priority:
            k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.SetPriorityClass(h, 0x8000)    # ABOVE_NORMAL_PRIORITY_CLASS
        return ok
    except (OSError, AttributeError):
        return False


def perf_cores() -> int:
    """Số nhân MẠNH (P-core). CPU không lai: số nhân vật lý. Không đọc được: nửa số luồng."""
    fallback = max(1, (os.cpu_count() or 2) // 2)
    if sys.platform != "win32":
        return fallback
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        size = wintypes.DWORD(0)
        k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))                    # 0 = RelationProcessorCore
        buf = (ctypes.c_ubyte * size.value)()
        if not k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(size)):
            return fallback
        raw = bytes(buf)
        classes: list[int] = []
        off = 0
        while off + 8 <= len(raw):
            rel = int.from_bytes(raw[off:off + 4], "little")
            n = int.from_bytes(raw[off + 4:off + 8], "little")
            if n <= 0:
                break
            if rel == 0:
                classes.append(raw[off + 9])   # PROCESSOR_RELATIONSHIP: Flags (1 byte), EfficiencyClass (1 byte)
            off += n
        if not classes:
            return fallback
        return max(1, classes.count(max(classes)))
    except (OSError, AttributeError, ValueError):
        return fallback


def parent_alive(pid: int) -> bool:
    """Tiến trình cha còn sống không (để tiến trình con tự thoát khi app chết)."""
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x00100000, False, pid)            # SYNCHRONIZE
    if not h:
        return False
    try:
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        return k32.WaitForSingleObject(h, 0) == 0x102      # WAIT_TIMEOUT = còn chạy
    finally:
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle(h)
