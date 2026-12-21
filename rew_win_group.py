"""Grupa Windows obejmuje tylko proces obliczeń i jego potomków."""
import ctypes as c
from ctypes import wintypes as w
import re


def _api():
    kernel = c.WinDLL("kernel32", use_last_error=True)
    for name, result, args in (
        ("CreateJobObjectW", w.HANDLE, [w.LPVOID, w.LPCWSTR]),
        ("OpenJobObjectW", w.HANDLE, [w.DWORD, w.BOOL, w.LPCWSTR]),
        ("AssignProcessToJobObject", w.BOOL, [w.HANDLE, w.HANDLE]),
        ("TerminateJobObject", w.BOOL, [w.HANDLE, w.UINT]),
        ("GetCurrentProcess", w.HANDLE, []),
        ("CloseHandle", w.BOOL, [w.HANDLE]),
    ):
        fn = getattr(kernel, name)
        fn.restype, fn.argtypes = result, args
    return kernel


def join(name):
    # Keep one private handle until this worker exits. Descendants inherit membership.
    if not re.fullmatch(r"Local\\REWDO_[0-9a-f]{32}", name):
        return
    k = _api()
    handle = k.CreateJobObjectW(None, name)
    if handle and (c.get_last_error() == 183 or not k.AssignProcessToJobObject(handle, k.GetCurrentProcess())):
        k.CloseHandle(handle)


def terminate(name):
    k = _api()
    handle = k.OpenJobObjectW(0x0008, False, name)  # JOB_OBJECT_TERMINATE
    if not handle:
        return False
    try:
        # A cancellation during startup can arrive just before AssignProcessToJobObject.
        # The caller also checks that the worker exits.
        return bool(k.TerminateJobObject(handle, 1))
    finally:
        k.CloseHandle(handle)
