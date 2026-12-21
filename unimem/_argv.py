"""Command-line splitting that matches the platform executing the command."""

from __future__ import annotations

import os
import shlex


def split_command(command: str) -> list[str]:
    """Split a user-supplied command matching platform quoting rules."""
    if os.name != "nt":
        return shlex.split(command)
    if not command.strip():
        return []
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    argc = ctypes.c_int(0)
    # Prefix a dummy argv[0] so Win32's special program-name parsing rules do
    # not corrupt quoted flags when the command string starts with an option.
    argv = shell32.CommandLineToArgvW(f"prog {command}", ctypes.byref(argc))
    if not argv:
        raise ctypes.WinError(ctypes.get_last_error()) from None  # type: ignore[attr-defined]
    try:
        return [argv[i] for i in range(1, argc.value)]
    finally:
        kernel32.LocalFree(argv)
