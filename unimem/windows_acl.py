"""Owner-only Windows file ACLs using only the standard library.

Python's POSIX mode bits do not represent Windows discretionary access control
lists. Credential files therefore need an explicit protected DACL on Windows;
the implementation lives here so callers do not silently treat ``chmod`` as if
it were meaningful access control.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from functools import lru_cache

_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_SE_DACL_PROTECTED = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_ERROR_INSUFFICIENT_BUFFER = 122
_SDDL_REVISION_1 = 1
_ACCESS_ALLOWED_ACE_TYPE = 0
_STANDARD_ACE_TYPES = frozenset((0, 1, 2, 3))
_GENERIC_ALL_FILE_MASK = 0x001F01FF
_SYSTEM_SID = "S-1-5-18"
_ADMINISTRATORS_SID = "S-1-5-32-544"
_OWNER_PSEUDO_SIDS = {"S-1-3-0", "S-1-3-4"}  # CREATOR OWNER / OWNER RIGHTS


@lru_cache(maxsize=1)
def _configure() -> tuple:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL),
    ]
    advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
    advapi32.GetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.WORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.GetAclInformation.argtypes = [ctypes.c_void_p, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD]
    advapi32.GetAclInformation.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL
    return advapi32, kernel32


def _winerror(result: int) -> None:
    if not result:
        raise ctypes.WinError(ctypes.get_last_error()) from None  # type: ignore[attr-defined]


def _sid_string(sid: int, advapi32, kernel32) -> str:
    text = wintypes.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(sid), ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error()) from None  # type: ignore[attr-defined]
    try:
        return str(text.value)
    finally:
        kernel32.LocalFree(text)


def current_user_sid() -> str:
    """The string SID of the access token running this process."""
    advapi32, kernel32 = _configure()
    token = wintypes.HANDLE()
    _winerror(advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)))
    try:
        needed = wintypes.DWORD()
        advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(needed))
        error = ctypes.get_last_error()  # type: ignore[attr-defined]
        if error != _ERROR_INSUFFICIENT_BUFFER or not needed.value:
            raise ctypes.WinError(error) from None  # type: ignore[attr-defined]
        buffer = ctypes.create_string_buffer(needed.value)
        _winerror(advapi32.GetTokenInformation(token, _TOKEN_USER, buffer, needed, ctypes.byref(needed)))
        # TOKEN_USER starts with SID_AND_ATTRIBUTES; its first pointer-sized
        # field is the user SID, followed in the same allocation by SID bytes.
        sid = ctypes.c_void_p.from_address(ctypes.addressof(buffer)).value
        if sid is None:
            raise PermissionError("process token did not contain a user SID")
        return _sid_string(sid, advapi32, kernel32)
    finally:
        kernel32.CloseHandle(token)


class _ACL_SIZE_INFORMATION(ctypes.Structure):
    _fields_ = [("AceCount", wintypes.DWORD), ("AclBytesInUse", wintypes.DWORD), ("AclBytesFree", wintypes.DWORD)]


def _security_path(path: str) -> str:
    value = os.fspath(path)
    if value.startswith("\\\\?\\"):
        return value
    if len(value) < 248:
        return value
    normalized = os.path.abspath(value).replace("/", "\\")
    if normalized.startswith("\\\\"):
        return "\\\\?\\UNC\\" + normalized[2:]
    return "\\\\?\\" + normalized


def file_dacl(path: str) -> list[tuple[int, int, str]]:
    """``(ace_type, access_mask, sid)`` entries in a file's DACL."""
    advapi32, kernel32 = _configure()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    result = advapi32.GetNamedSecurityInfoW(
        _security_path(path),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if result:
        raise ctypes.WinError(result) from None  # type: ignore[attr-defined]
    try:
        if not dacl.value:
            raise PermissionError(f"file has a NULL DACL (grants full access to Everyone): {path}")
        info = _ACL_SIZE_INFORMATION()
        # AclSizeInformation has enum value 2.
        _winerror(advapi32.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2))
        entries = []
        for index in range(info.AceCount):
            ace = ctypes.c_void_p()
            _winerror(advapi32.GetAce(dacl, index, ctypes.byref(ace)))
            if ace.value is None:
                raise PermissionError(f"file DACL entry {index} is unreadable: {path}")
            ace_type = ctypes.c_ubyte.from_address(ace.value).value
            if ace_type not in _STANDARD_ACE_TYPES:
                raise PermissionError(f"file DACL entry {index} uses unsupported ACE type {ace_type}: {path}")
            mask = ctypes.c_uint32.from_address(ace.value + 4).value
            sid_address = ace.value + 8
            entries.append((ace_type, mask, _sid_string(sid_address, advapi32, kernel32)))
        return entries
    finally:
        kernel32.LocalFree(descriptor)


def _file_dacl_protected(path: str) -> bool:
    """Whether inheritance is blocked for a file DACL."""
    advapi32, kernel32 = _configure()
    descriptor = ctypes.c_void_p()
    result = advapi32.GetNamedSecurityInfoW(
        _security_path(path),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        None,
        None,
        ctypes.byref(descriptor),
    )
    if result:
        raise ctypes.WinError(result) from None  # type: ignore[attr-defined]
    try:
        control = wintypes.WORD()
        revision = wintypes.DWORD()
        _winerror(advapi32.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)))
        return bool(control.value & _SE_DACL_PROTECTED)
    finally:
        kernel32.LocalFree(descriptor)


def file_owner_sid(path: str) -> str:
    """The string SID owning a file."""
    advapi32, kernel32 = _configure()
    owner = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    result = advapi32.GetNamedSecurityInfoW(
        _security_path(path),
        _SE_FILE_OBJECT,
        _OWNER_SECURITY_INFORMATION,
        ctypes.byref(owner),
        None,
        None,
        None,
        ctypes.byref(descriptor),
    )
    if result:
        raise ctypes.WinError(result) from None  # type: ignore[attr-defined]
    try:
        if not owner.value:
            raise PermissionError(f"file has no owner SID: {path}")
        return _sid_string(owner.value, advapi32, kernel32)
    finally:
        kernel32.LocalFree(descriptor)


def assert_owner_only(path: str) -> None:
    """Fail unless a Windows file DACL grants access only to its current-user owner.

    Unlike :func:`make_owner_only`, this never repairs the file. Long-lived
    signing keys use it so post-creation exposure is a hard integrity failure,
    matching POSIX mode validation instead of silently continuing to trust a
    credential after its ACL was loosened.
    """
    if os.name != "nt":
        if os.stat(path).st_mode & 0o077:
            raise PermissionError(f"credential file requires owner-only access: {path}")
        return
    sid = current_user_sid()
    if file_owner_sid(path) != sid:
        raise PermissionError(f"credential file is not owned by the current user: {path}")
    entries = file_dacl(path)
    if (
        len(entries) != 1
        or entries[0][0] != _ACCESS_ALLOWED_ACE_TYPE
        or entries[0][2] != sid
        or not _file_dacl_protected(path)
    ):
        raise PermissionError(f"credential file requires owner-only access: {path}")


def ensure_private_credential(path: str) -> None:
    """Validate a Windows credential ACL, migrating safe legacy inheritance.

    Pre-upgrade Windows stores inherited the containing profile's DACL. Those
    entries normally grant full control to the owner, SYSTEM and
    Administrators; the latter two are the Windows analogue of POSIX root for a
    user-private file. Such a DACL is tightened in place so upgrades do not
    break every existing store. An ACE for any other principal means the
    credential may already have been exposed and is rejected instead of being
    silently trusted.
    """
    if os.name != "nt":
        assert_owner_only(path)
        return
    sid = current_user_sid()
    if file_owner_sid(path) != sid:
        raise PermissionError(f"credential file is not owned by the current user: {path}")
    entries = file_dacl(path)
    trusted = {sid, _SYSTEM_SID, _ADMINISTRATORS_SID, *_OWNER_PSEUDO_SIDS}
    if any(ace_type != _ACCESS_ALLOWED_ACE_TYPE or ace_sid not in trusted for ace_type, _mask, ace_sid in entries):
        raise PermissionError(f"credential file requires owner-only access: {path}")
    make_owner_only(path)


def make_owner_only(path: str) -> None:
    """Replace a Windows file DACL with full control for only the current user.

    The DACL is protected from inheritance. The result is read back so an API
    or filesystem that cannot represent the requested policy fails closed
    rather than leaving a credential exposed under a weaker ACL.
    """
    if os.name != "nt":
        os.chmod(path, 0o600)
        return
    advapi32, kernel32 = _configure()
    sid = current_user_sid()
    if file_owner_sid(path) != sid:
        raise PermissionError(f"credential file is not owned by the current user: {path}")
    existing = file_dacl(path)
    if (
        len(existing) == 1
        and existing[0][0] == _ACCESS_ALLOWED_ACE_TYPE
        and (existing[0][1] & _GENERIC_ALL_FILE_MASK) == _GENERIC_ALL_FILE_MASK
        and existing[0][2] == sid
        and _file_dacl_protected(path)
    ):
        return
    descriptor = ctypes.c_void_p()
    length = wintypes.ULONG()
    sddl = f"D:P(A;;FA;;;{sid})"
    _winerror(
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, _SDDL_REVISION_1, ctypes.byref(descriptor), ctypes.byref(length)
        )
    )
    try:
        present = wintypes.BOOL()
        defaulted = wintypes.BOOL()
        dacl = ctypes.c_void_p()
        _winerror(
            advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
            )
        )
        if not present.value or not dacl.value:
            raise PermissionError("could not construct an owner-only credential ACL")
        result = advapi32.SetNamedSecurityInfoW(
            _security_path(path),
            _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            dacl,
            None,
        )
        if result:
            raise ctypes.WinError(result) from None  # type: ignore[attr-defined]
    finally:
        kernel32.LocalFree(descriptor)
    entries = file_dacl(path)
    if (
        len(entries) != 1
        or entries[0][0] != _ACCESS_ALLOWED_ACE_TYPE
        or entries[0][2] != sid
        or not _file_dacl_protected(path)
    ):
        raise PermissionError(f"could not verify owner-only credential ACL for {path}")
