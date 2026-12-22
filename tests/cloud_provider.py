"""A sync app for tests: it fills a folder with online-only files and notes down every request to download one.

Run as ``python cloud_provider.py FOLDER LOG name:size ...``. It uses the same Windows interface as OneDrive and
Dropbox, never delivers any content, and unregisters the folder when its input is closed.
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

_UNSUCCESSFUL = ctypes.c_long(0xC000CF1D).value  # STATUS_CLOUD_FILE_UNSUCCESSFUL


class _Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


class _Registration(ctypes.Structure):
    _fields_ = [("size", wintypes.ULONG), ("name", wintypes.LPCWSTR), ("version", wintypes.LPCWSTR),
                ("root_identity", ctypes.c_void_p), ("root_identity_length", wintypes.DWORD),
                ("file_identity", ctypes.c_void_p), ("file_identity_length", wintypes.DWORD), ("provider", _Guid)]


class _Policies(ctypes.Structure):
    _fields_ = [("size", wintypes.ULONG), ("hydration", wintypes.USHORT), ("hydration_modifier", wintypes.USHORT),
                ("population", wintypes.USHORT), ("population_modifier", wintypes.USHORT), ("in_sync", wintypes.DWORD),
                ("hard_link", wintypes.DWORD), ("management", wintypes.DWORD)]


class _Placeholder(ctypes.Structure):
    _fields_ = [("name", wintypes.LPCWSTR), ("created", ctypes.c_longlong), ("accessed", ctypes.c_longlong),
                ("written", ctypes.c_longlong), ("changed", ctypes.c_longlong), ("attributes", wintypes.DWORD),
                ("file_size", ctypes.c_longlong), ("identity", ctypes.c_void_p), ("identity_length", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("result", ctypes.c_long), ("usn", ctypes.c_longlong)]


class _CallbackInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("connection", ctypes.c_longlong), ("context", ctypes.c_void_p),
                ("volume_guid", wintypes.LPCWSTR), ("volume", wintypes.LPCWSTR), ("serial", wintypes.DWORD),
                ("root_id", ctypes.c_longlong), ("root_identity", ctypes.c_void_p),
                ("root_identity_length", wintypes.DWORD), ("file_id", ctypes.c_longlong),
                ("file_size", ctypes.c_longlong), ("identity", ctypes.c_void_p), ("identity_length", wintypes.DWORD),
                ("path", wintypes.LPCWSTR), ("transfer", ctypes.c_longlong), ("priority", ctypes.c_ubyte),
                ("correlation", ctypes.c_void_p), ("process", ctypes.c_void_p), ("request", ctypes.c_longlong)]


class _Operation(ctypes.Structure):
    _fields_ = [("size", wintypes.ULONG), ("type", wintypes.DWORD), ("connection", ctypes.c_longlong),
                ("transfer", ctypes.c_longlong), ("correlation", ctypes.c_void_p), ("status", ctypes.c_void_p),
                ("request", ctypes.c_longlong)]


class _Transfer(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulonglong), ("flags", wintypes.DWORD), ("status", ctypes.c_long),
                ("buffer", ctypes.c_void_p), ("offset", ctypes.c_longlong), ("length", ctypes.c_longlong)]


_Callback = ctypes.WINFUNCTYPE(None, ctypes.POINTER(_CallbackInfo), ctypes.c_void_p)


class _CallbackEntry(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("callback", ctypes.c_void_p)]


def main(folder: str, log: str, files: list[str]) -> None:
    api = ctypes.WinDLL("cldapi")
    for name in ("CfRegisterSyncRoot", "CfCreatePlaceholders", "CfConnectSyncRoot", "CfDisconnectSyncRoot",
                 "CfUnregisterSyncRoot", "CfExecute"):
        getattr(api, name).restype = ctypes.HRESULT

    @_Callback
    def fetch(info, _parameters):
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(f"{info.contents.path}\n")
        operation = _Operation(ctypes.sizeof(_Operation), 0, info.contents.connection, info.contents.transfer,
                               None, None, info.contents.request)
        answer = _Transfer(ctypes.sizeof(_Transfer), 0, _UNSUCCESSFUL, None, 0, info.contents.file_size)
        api.CfExecute(ctypes.byref(operation), ctypes.byref(answer))

    identity = ctypes.create_string_buffer(b"unifile-test")
    where = ctypes.cast(identity, ctypes.c_void_p)
    registration = _Registration(ctypes.sizeof(_Registration), "UniFile tests", "1", where, 12, None, 0,
                                 _Guid((ctypes.c_ubyte * 16)(*b"unifile-tests-00")))
    policies = _Policies(ctypes.sizeof(_Policies), 2, 0, 2, 0, 0, 1, 0)  # whole files, listed in full, links allowed
    api.CfRegisterSyncRoot(folder, ctypes.byref(registration), ctypes.byref(policies), 2)
    try:
        now = time.time_ns() // 100 + 116444736000000000
        for file in files:
            relative, _, size = file.rpartition(":")
            parent = Path(folder, relative).parent
            parent.mkdir(parents=True, exist_ok=True)
            entry = _Placeholder(Path(relative).name, now, now, now, now, 0x80, int(size), where, 12, 2, 0, 0)
            api.CfCreatePlaceholders(str(parent), ctypes.byref(entry), 1, 0, None)
        connection = ctypes.c_longlong()
        table = (_CallbackEntry * 2)((0, ctypes.cast(fetch, ctypes.c_void_p)), (0xFFFFFFFF, None))
        api.CfConnectSyncRoot(folder, table, None, 4, ctypes.byref(connection))
        print("ready", flush=True)
        sys.stdin.read()
        api.CfDisconnectSyncRoot(connection)
    finally:
        api.CfUnregisterSyncRoot(folder)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
