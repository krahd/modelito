"""Native Windows private-object evidence, not a Windows lifecycle backend.

The caller must already own an open, no-follow handle. This read-only check
does not prove namespace safety, future permissions, or exclusive process use.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import os
import re
from typing import Any, Callable, Iterator
import subprocess
from uuid import uuid4


class WindowsPrivateStateError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Windows private-state evidence unavailable: {code}")


class WindowsPrivateObjectAbsent(WindowsPrivateStateError):
    """A native open-only lookup reported a missing literal child name.

    This is a bounded observation, not a durable reservation. Other native
    failures (including sharing, permissions, path or creation failures) do
    not establish absence. Preserve the existing error code for callers.
    """

    def __init__(self) -> None:
        super().__init__("child_open_failed")


@dataclass(frozen=True)
class WindowsPrivateHandleEvidence:
    volume_serial: int
    file_index: int
    directory: bool


class _FileInfo(C.Structure):
    _fields_ = [
        ("attributes", W.DWORD), ("creation", W.FILETIME),
        ("access", W.FILETIME), ("write", W.FILETIME),
        ("volume", W.DWORD), ("size_high", W.DWORD), ("size_low", W.DWORD),
        ("links", W.DWORD), ("index_high", W.DWORD), ("index_low", W.DWORD),
    ]


class _Acl(C.Structure):
    _fields_ = [
        ("revision", C.c_ubyte), ("reserved", C.c_ubyte),
        ("size", W.WORD), ("count", W.WORD), ("reserved2", W.WORD),
    ]


class _AceHeader(C.Structure):
    _fields_ = [("type", C.c_ubyte), ("flags", C.c_ubyte), ("size", W.WORD)]


class _TokenUser(C.Structure):
    _fields_ = [("sid", C.c_void_p), ("attributes", W.DWORD)]


def _bind(dll: Any, name: str, result: Any, *arguments: Any) -> Any:
    function = getattr(dll, name)
    function.argtypes = list(arguments)
    function.restype = result
    return function


class _Win32:
    def __init__(self) -> None:
        load = getattr(C, "WinDLL")
        kernel = load("kernel32", use_last_error=True)
        security = load("advapi32", use_last_error=True)
        pointer = C.POINTER(C.c_void_p)
        dword_pointer = C.POINTER(W.DWORD)
        self.close = _bind(kernel, "CloseHandle", W.BOOL, W.HANDLE)
        self.free = _bind(kernel, "LocalFree", C.c_void_p, C.c_void_p)
        self.lock_file = _bind(kernel, "LockFile", W.BOOL,
                               W.HANDLE, W.DWORD, W.DWORD, W.DWORD, W.DWORD)
        self.unlock_file = _bind(kernel, "UnlockFile", W.BOOL,
                                 W.HANDLE, W.DWORD, W.DWORD, W.DWORD, W.DWORD)
        self.process = _bind(kernel, "GetCurrentProcess", W.HANDLE)
        self.thread = _bind(kernel, "GetCurrentThread", W.HANDLE)
        self.file_type = _bind(kernel, "GetFileType", W.DWORD, W.HANDLE)
        self.file_info = _bind(kernel, "GetFileInformationByHandle", W.BOOL,
                               W.HANDLE, C.POINTER(_FileInfo))
        self.volume_info = _bind(
            kernel, "GetVolumeInformationByHandleW", W.BOOL, W.HANDLE,
            W.LPWSTR, W.DWORD, dword_pointer, dword_pointer, dword_pointer,
            W.LPWSTR, W.DWORD,
        )
        self.thread_token = _bind(security, "OpenThreadToken", W.BOOL,
                                  W.HANDLE, W.DWORD, W.BOOL, pointer)
        self.process_token = _bind(security, "OpenProcessToken", W.BOOL,
                                   W.HANDLE, W.DWORD, pointer)
        self.token_info = _bind(security, "GetTokenInformation", W.BOOL,
                                W.HANDLE, C.c_int, C.c_void_p, W.DWORD, dword_pointer)
        self.security_info = _bind(
            security, "GetSecurityInfo", W.DWORD, W.HANDLE, C.c_int, W.DWORD,
            pointer, pointer, pointer, pointer, pointer,
        )
        self.sd_valid = _bind(security, "IsValidSecurityDescriptor", W.BOOL, C.c_void_p)
        self.sd_control = _bind(security, "GetSecurityDescriptorControl", W.BOOL,
                                C.c_void_p, C.POINTER(W.WORD), dword_pointer)
        self.acl_valid = _bind(security, "IsValidAcl", W.BOOL, C.c_void_p)
        self.sid_valid = _bind(security, "IsValidSid", W.BOOL, C.c_void_p)
        self.sid_length = _bind(security, "GetLengthSid", W.DWORD, C.c_void_p)
        self.sid_equal = _bind(security, "EqualSid", W.BOOL, C.c_void_p, C.c_void_p)
        self.get_ace = _bind(security, "GetAce", W.BOOL,
                             C.c_void_p, W.DWORD, pointer)


def _require(condition: Any, code: str) -> None:
    if not condition:
        raise WindowsPrivateStateError(code)


def _current_sid(api: _Win32) -> tuple[Any, int]:
    """Return the backing token buffer and its SID address together."""
    token = C.c_void_p()
    last_error = getattr(C, "get_last_error")
    # Lifecycle identity is process-owned. An impersonated thread must not
    # silently borrow the process user's ACL evidence.
    if api.thread_token(api.thread(), 0x0008, True, C.byref(token)):
        api.close(token)
        raise WindowsPrivateStateError("impersonated_thread")
    _require(last_error() == 1008, "token_unknown")  # ERROR_NO_TOKEN
    _require(api.process_token(api.process(), 0x0008, C.byref(token)), "token_unknown")
    try:
        needed = W.DWORD()
        success = api.token_info(token, 1, None, 0, C.byref(needed))
        _require(not success and last_error() == 122 and
                 C.sizeof(_TokenUser) <= needed.value <= 65536, "token_unknown")
        buffer = C.create_string_buffer(needed.value)
        _require(api.token_info(token, 1, buffer, needed.value, C.byref(needed)), "token_unknown")
        sid = C.cast(buffer, C.POINTER(_TokenUser)).contents.sid
        _require(sid and api.sid_valid(sid), "token_unknown")
        return buffer, int(sid)
    finally:
        api.close(token)


def _check_dacl(api: _Win32, handle: int, current_sid: int) -> None:
    owner, dacl, descriptor = C.c_void_p(), C.c_void_p(), C.c_void_p()
    try:
        # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION.
        result = api.security_info(handle, 1, 0x00000005, C.byref(owner), None,
                                   C.byref(dacl), None, C.byref(descriptor))
        _require(result == 0 and descriptor.value, "security_unknown")
        _require(api.sd_valid(descriptor), "security_unknown")
        _require(owner.value and api.sid_valid(owner) and
                 api.sid_equal(owner, current_sid), "owner_mismatch")
        control, revision = W.WORD(), W.DWORD()
        _require(api.sd_control(descriptor, C.byref(control), C.byref(revision)),
                 "security_unknown")
        # Protected, present DACL; reject null DACL, default inheritance,
        # inherited/object/callback/conditional ACEs, and all non-owner grants.
        _require(control.value & 0x1004 == 0x1004 and dacl.value and
                 api.acl_valid(dacl), "dacl_not_private")
        acl = C.cast(dacl, C.POINTER(_Acl)).contents
        _require(acl.count == 1, "dacl_not_private")
        ace = C.c_void_p()
        _require(api.get_ace(dacl, 0, C.byref(ace)) and ace.value, "dacl_not_private")
        address = ace.value
        if address is None:
            raise WindowsPrivateStateError("dacl_not_private")
        header = C.cast(ace, C.POINTER(_AceHeader)).contents
        _require(header.type == 0 and header.flags == 0 and header.size >= 16,
                 "dacl_not_private")
        mask = W.DWORD.from_address(address + 4).value
        sid = C.c_void_p(address + 8)
        _require(api.sid_valid(sid) and api.sid_length(sid) <= header.size - 8 and
                 api.sid_equal(sid, current_sid), "dacl_not_private")
        # Deliberately narrow: the one explicit ACE must grant FILE_ALL_ACCESS
        # to the current user. Other ACL shapes are not yet supported.
        _require(mask == 0x001F01FF, "dacl_not_private")
    finally:
        if descriptor.value:
            api.free(descriptor)


def inspect_windows_private_handle(
    handle: int, *, directory: bool
) -> WindowsPrivateHandleEvidence:
    """Observe one existing NTFS object's owner and protected owner-only DACL.

    No object is opened, created, repaired, locked or closed here. The caller
    must use an appropriate no-follow handle, hold it across subsequent work
    and separately establish safe directory-relative operations.
    """
    if os.name != "nt":
        raise WindowsPrivateStateError("unsupported_platform")
    if type(handle) is not int or handle <= 0 or handle == C.c_void_p(-1).value:
        raise WindowsPrivateStateError("invalid_handle")
    if type(directory) is not bool:
        raise ValueError("directory must be a boolean")
    try:
        api = _Win32()
        _require(api.file_type(handle) == 1, "unsupported_object")
        info = _FileInfo()
        _require(api.file_info(handle, C.byref(info)), "identity_unknown")
        _require(not info.attributes & 0x0400, "reparse_point")
        _require(bool(info.attributes & 0x0010) is directory, "wrong_object_kind")
        _require(directory or info.links == 1, "hard_link")
        flags = W.DWORD()
        filesystem = C.create_unicode_buffer(64)
        _require(api.volume_info(handle, None, 0, None, None, C.byref(flags),
                                 filesystem, len(filesystem)), "volume_unknown")
        _require(flags.value & 0x00000008 and filesystem.value.upper() == "NTFS",
                 "unsupported_volume")
        buffer, sid = _current_sid(api)
        _check_dacl(api, handle, sid)
        # Keep the token buffer alive through the SID comparison.
        _require(buffer is not None, "token_unknown")
        index = (int(info.index_high) << 32) | int(info.index_low)
        _require(index != 0, "identity_unknown")
        return WindowsPrivateHandleEvidence(int(info.volume), index, directory)
    except WindowsPrivateStateError:
        raise
    except Exception:
        raise WindowsPrivateStateError("native_api_unavailable") from None


# Native directory-relative operations are intentionally separate from the
# read-only inspector. No lifecycle caller is enabled by this primitive.
class _UnicodeString(C.Structure):
    _fields_ = [
        ("length", W.USHORT), ("maximum_length", W.USHORT), ("buffer", C.c_void_p),
    ]


class _ObjectAttributes(C.Structure):
    _fields_ = [
        ("length", W.ULONG), ("root", W.HANDLE),
        ("name", C.POINTER(_UnicodeString)), ("attributes", W.ULONG),
        ("descriptor", C.c_void_p), ("quality_of_service", C.c_void_p),
    ]


class _IoStatusBlock(C.Structure):
    _fields_ = [("status_or_pointer", C.c_void_p), ("information", C.c_size_t)]


def _child_name(name: str) -> None:
    # Restricted single ASCII component: never pass alternate data streams,
    # traversal, NT object paths, DOS device names or normalisation aliases.
    if (not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", name)
            or name in (".", "..") or name.endswith(".")
            or name.split(".", 1)[0].upper() in {
                "CON", "PRN", "AUX", "NUL",
                *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10)),
            }):
        raise WindowsPrivateStateError("invalid_child_name")


@contextmanager
def _private_descriptor(api: _Win32) -> Iterator[C.c_void_p]:
    """Create a protected explicit owner-only descriptor, without ACL repair."""
    security = getattr(C, "WinDLL")("advapi32", use_last_error=True)
    pointer = C.POINTER(C.c_void_p)
    sid_to_string = _bind(security, "ConvertSidToStringSidW", W.BOOL,
                          C.c_void_p, pointer)
    convert = _bind(
        security, "ConvertStringSecurityDescriptorToSecurityDescriptorW", W.BOOL,
        W.LPCWSTR, W.DWORD, pointer, C.POINTER(W.DWORD),
    )
    token_buffer, sid = _current_sid(api)
    sid_string, descriptor = C.c_void_p(), C.c_void_p()
    try:
        _require(sid_to_string(sid, C.byref(sid_string)) and sid_string.value,
                 "security_descriptor_unknown")
        text = C.wstring_at(sid_string)
        _require(re.fullmatch(r"S-1-[0-9]+(?:-[0-9]+)+", text),
                 "security_descriptor_unknown")
        _require(convert(f"O:{text}D:P(A;;FA;;;{text})", 1,
                         C.byref(descriptor), None) and descriptor.value,
                 "security_descriptor_unknown")
        _require(token_buffer is not None, "token_unknown")
        yield descriptor
    finally:
        if descriptor.value:
            api.free(descriptor)
        if sid_string.value:
            api.free(sid_string)


def _relative_open(api: _Win32, parent: int, name: str, *, directory: bool,
                   create: bool, descriptor: C.c_void_p | None,
                   access: int = 0x001F01FF, open_if: bool = False,
                   share: int = 3) -> int:
    ntdll = getattr(C, "WinDLL")("ntdll", use_last_error=True)
    nt_create = _bind(
        ntdll, "NtCreateFile", W.LONG, C.POINTER(C.c_void_p), W.ULONG,
        C.POINTER(_ObjectAttributes), C.POINTER(_IoStatusBlock),
        C.c_void_p, W.ULONG, W.ULONG, W.ULONG, W.ULONG, C.c_void_p, W.ULONG,
    )
    # Root traversal also accepts validated Unicode path components.
    # UNICODE_STRING lengths are bytes, not Python code points.
    encoded = name.encode("utf-16-le")
    buffer = C.create_string_buffer(encoded + b"\0\0")
    native_name = _UnicodeString(len(encoded), len(encoded) + 2,
                                 C.cast(buffer, C.c_void_p))
    attributes = _ObjectAttributes(
        C.sizeof(_ObjectAttributes), parent, C.pointer(native_name),
        0x40, descriptor, None,  # OBJ_CASE_INSENSITIVE; no inheritable handle.
    )
    io_status, handle = _IoStatusBlock(), C.c_void_p()
    # Single component anchored to a held directory; never follow the final
    # reparse point. FILE_CREATE is exclusive and FILE_OPEN never creates.
    # Synchronous handle; sharing never permits deletion. Receipt reads
    # narrow the default read/write sharing to read-only sharing.
    flags = 0x00200020 | (0x00000001 if directory else 0x00000040)
    # FILE_OPEN_IF never overwrites an existing file. Restrict this mode
    # to the dedicated sentinel caller; an existing ACL is never repaired.
    _require(not open_if or (not create and not directory and descriptor is not None),
             "invalid_open_disposition")
    disposition = 3 if open_if else (2 if create else 1)
    expected_information = (1, 2) if open_if else ((2,) if create else (1,))
    status = nt_create(C.byref(handle), access, C.byref(attributes),
                       C.byref(io_status), None, 0x80, share, disposition,
                       flags, None, 0)
    value = handle.value
    if (status != 0 or value is None or value == C.c_void_p(-1).value
            or io_status.information not in expected_information):
        if value and value != C.c_void_p(-1).value:
            api.close(value)
        # Only an open-only, single-component lookup with no returned handle
        # and STATUS_OBJECT_NAME_NOT_FOUND establishes observed absence.
        # Never interpret a sharing/ACL error, collision, path error or
        # anomalous handle/result as absence.
        if (not create and not open_if and value is None
                and (status & 0xFFFFFFFF) == 0xC0000034):
            raise WindowsPrivateObjectAbsent()
        raise WindowsPrivateStateError("child_open_failed")
    return int(value)


@contextmanager
def open_windows_private_child(
    parent: int, name: str, *, directory: bool, create: bool = False,
) -> Iterator[tuple[int, WindowsPrivateHandleEvidence]]:
    """Open or exclusively create one private child of a checked parent handle.

    Caller must keep the no-follow parent handle open and must not concurrently
    close or repurpose it. This primitive does not open a pathname, traverse
    multiple components, repair ACLs, acquire a lock, or establish process
    ownership. The child handle is valid only inside the context. A failed
    post-create verification may leave an empty object; never delete an
    unverified target as compensation.
    """
    with _open_private_child(parent, name, directory=directory, create=create,
                             access=0x001F01FF) as child:
        yield child


@contextmanager
def _open_private_child(
    parent: int, name: str, *, directory: bool, create: bool, access: int,
    open_if: bool = False, share: int = 3,
) -> Iterator[tuple[int, WindowsPrivateHandleEvidence]]:
    _child_name(name)
    if type(directory) is not bool or type(create) is not bool:
        raise ValueError("directory and create must be booleans")
    before = inspect_windows_private_handle(parent, directory=True)
    api = _Win32()
    if create or open_if:
        with _private_descriptor(api) as descriptor:
            handle = _relative_open(api, parent, name, directory=directory,
                                    create=create, descriptor=descriptor, access=access,
                                    open_if=open_if, share=share)
    else:
        handle = _relative_open(api, parent, name, directory=directory,
                                create=False, descriptor=None, access=access, share=share)
    try:
        evidence = inspect_windows_private_handle(handle, directory=directory)
        after = inspect_windows_private_handle(parent, directory=True)
        _require(after == before and evidence.volume_serial == before.volume_serial,
                 "namespace_identity_unknown")
        yield handle, evidence
    finally:
        _require(api.close(handle), "child_close_failed")

@contextmanager
def try_windows_private_lock(
    parent: int, name: str, *, initialize: bool = False,
) -> Iterator[WindowsPrivateHandleEvidence]:
    """Acquire an immediate exclusive byte-range lock on an existing child.

    By default the sentinel must already exist. Explicit initialize=True
    permits native create-or-open under the verified private parent, with
    owner-only creation ACL and no overwrite, repair, truncation or removal.
    The same verified handle is held from opening through lock release.
    Initialization also refuses a nonempty sentinel without changing it.
    Hold the same parent throughout and use the same sentinel for all
    participating processes. This does not prove exclusive use of a service
    or exclude nonparticipants from operating on other files.
    """
    if type(initialize) is not bool:
        raise ValueError("initialize must be a boolean")
    # FILE_GENERIC_READ | FILE_GENERIC_WRITE, without DELETE. Full access
    # includes DELETE and is incompatible with another no-delete-share handle.
    # Keep no-delete sharing, so the sentinel cannot be replaced while held.
    with _open_private_child(parent, name, directory=False, create=False,
                             access=0x0012019F, open_if=initialize) as (handle, evidence):
        api = _Win32()
        # LockFile on our synchronous child handle never waits for a competing
        # lock; locking a byte beyond EOF is valid and does not extend the file.
        if not api.lock_file(handle, 0, 0, 1, 0):
            code = getattr(C, "get_last_error")()
            raise WindowsPrivateStateError(
                "lock_busy" if code == 33 else "lock_unavailable"
            )
        try:
            _require(inspect_windows_private_handle(handle, directory=False) == evidence,
                     "namespace_identity_unknown")
            if initialize:
                info = _FileInfo()
                _require(api.file_info(handle, C.byref(info)), "identity_unknown")
                _require(info.size_high == 0 and info.size_low == 0,
                         "sentinel_not_empty")
            yield evidence
        finally:
            _require(api.unlock_file(handle, 0, 0, 1, 0), "lock_release_failed")

class _RenameInformation(C.Structure):
    _fields_ = [
        ("replace", W.ULONG), ("root", W.HANDLE),
        ("name_length", W.ULONG), ("name", W.WCHAR * 1),
    ]


def _write_receipt_bytes(handle: int, body: bytes) -> None:
    kernel = getattr(C, "WinDLL")("kernel32", use_last_error=True)
    write = _bind(kernel, "WriteFile", W.BOOL, W.HANDLE, C.c_void_p,
                  W.DWORD, C.POINTER(W.DWORD), C.c_void_p)
    flush = _bind(kernel, "FlushFileBuffers", W.BOOL, W.HANDLE)
    written = W.DWORD()
    buffer = C.create_string_buffer(body)
    _require(write(handle, buffer, len(body), C.byref(written), None)
             and written.value == len(body), "receipt_write_failed")
    _require(flush(handle), "receipt_flush_failed")


def _rename_receipt_exclusive(handle: int, name: str) -> None:
    # Native FileRenameInformation, with a simple filename and NULL
    # RootDirectory: rename the opened source within its existing directory.
    # ReplaceIfExists is false. Neither a pathname lookup of the source nor
    # deletion/replacement of an existing destination is permitted.
    ntdll = getattr(C, "WinDLL")("ntdll", use_last_error=True)
    rename = _bind(ntdll, "NtSetInformationFile", W.LONG, W.HANDLE,
                   C.POINTER(_IoStatusBlock), C.c_void_p, W.ULONG, C.c_int)
    encoded = name.encode("utf-16-le")
    size = C.sizeof(_RenameInformation) + len(encoded)
    buffer = C.create_string_buffer(size)
    fields = C.cast(buffer, C.POINTER(_RenameInformation)).contents
    fields.replace = 0
    fields.root = None
    fields.name_length = len(encoded)
    C.memmove(C.addressof(buffer) + _RenameInformation.name.offset,
              encoded, len(encoded))
    status = _IoStatusBlock()
    _require(rename(handle, C.byref(status), buffer, size, 10) == 0,
             "receipt_publication_failed")


def publish_windows_private_receipt(
    parent: int, name: str, body: bytes,
) -> WindowsPrivateHandleEvidence:
    """Publish one bounded byte payload to a previously absent receipt name.

    The caller must hold the verified parent and its dedicated interprocess
    lock throughout, and validate the receipt schema before calling. This
    internal primitive neither acquires a trusted root nor retires existing
    receipts. It exclusively creates a random private temporary file, writes
    and flushes all bytes, rechecks evidence, then renames the same handle
    without replacement. Failure may leave a private temporary file; never
    delete by pathname or remove a destination after uncertain publication.
    A successful rename is atomic namespace publication, not a guarantee of
    power-loss durability of the directory entry.
    """
    _child_name(name)
    _require(name.endswith(".json"), "invalid_receipt_name")
    if type(body) is not bytes or not 0 < len(body) <= 64 * 1024:
        raise ValueError("Receipt body must be 1–65536 bytes")
    before = inspect_windows_private_handle(parent, directory=True)
    temporary = f"receipt-{uuid4().hex}.tmp"
    # Full access includes DELETE, needed to rename the exact source handle.
    with open_windows_private_child(parent, temporary, directory=False,
                                    create=True) as (handle, evidence):
        _write_receipt_bytes(handle, body)
        api = _Win32()
        info = _FileInfo()
        _require(api.file_info(handle, C.byref(info)), "identity_unknown")
        _require((int(info.size_high) << 32) | int(info.size_low) == len(body),
                 "receipt_write_failed")
        _require(inspect_windows_private_handle(handle, directory=False) == evidence
                 and inspect_windows_private_handle(parent, directory=True) == before,
                 "namespace_identity_unknown")
        _rename_receipt_exclusive(handle, name)
        _require(inspect_windows_private_handle(handle, directory=False) == evidence
                 and inspect_windows_private_handle(parent, directory=True) == before,
                 "namespace_identity_unknown")
        return evidence


def read_windows_private_receipt(
    parent: int, name: str,
) -> tuple[bytes, WindowsPrivateHandleEvidence]:
    """Read exact bounded receipt bytes under a held private parent and lock.

    The caller validates the schema, and must not treat bytes or object
    identity as process ownership. No creation, repair, retirement or
    pathname lookup occurs. Refuse overlapping ordinary write/delete handles;
    mapped writes and same-user nonparticipants are outside this guarantee.
    """
    _child_name(name)
    _require(name.endswith(".json"), "invalid_receipt_name")
    before = inspect_windows_private_handle(parent, directory=True)
    # FILE_GENERIC_READ with FILE_SHARE_READ only. Existing ordinary writers
    # and deleters cannot coexist with this handle.
    with _open_private_child(parent, name, directory=False, create=False,
                             access=0x00120089, share=1) as (handle, evidence):
        return _read_verified_receipt(parent, handle, evidence, before), evidence


def _read_verified_receipt(
    parent: int, handle: int, evidence: WindowsPrivateHandleEvidence,
    before: WindowsPrivateHandleEvidence,
) -> bytes:
    """Read from the same already-open handle, with no pathname reopen."""
    api = _Win32()
    first, last = _FileInfo(), _FileInfo()
    _require(api.file_info(handle, C.byref(first)), "identity_unknown")
    size = (int(first.size_high) << 32) | int(first.size_low)
    _require(0 < size <= 64 * 1024, "receipt_size_invalid")
    kernel = getattr(C, "WinDLL")("kernel32", use_last_error=True)
    read = _bind(kernel, "ReadFile", W.BOOL, W.HANDLE, C.c_void_p,
                 W.DWORD, C.POINTER(W.DWORD), C.c_void_p)
    buffer = C.create_string_buffer(size + 1)
    count = W.DWORD()
    _require(read(handle, buffer, size + 1, C.byref(count), None)
             and count.value == size, "receipt_read_failed")
    _require(api.file_info(handle, C.byref(last)), "identity_unknown")
    _require(first.size_high == last.size_high
             and first.size_low == last.size_low
             and first.write.dwLowDateTime == last.write.dwLowDateTime
             and first.write.dwHighDateTime == last.write.dwHighDateTime,
             "receipt_changed")
    _require(inspect_windows_private_handle(handle, directory=False) == evidence
             and inspect_windows_private_handle(parent, directory=True) == before,
             "namespace_identity_unknown")
    return buffer.raw[:size]


def retire_windows_private_receipt(
    parent: int, name: str, *, expected_body: bytes,
    expected_evidence: WindowsPrivateHandleEvidence,
) -> None:
    """Mark only the previously observed private receipt for deletion on close.

    Hold the verified parent and participating lock throughout; the caller
    must independently validate the receipt and authorise retirement.
    Compare both identity and exact bytes on the same exclusive handle used
    for disposition. A successful call acknowledges native disposition and
    handle closure, not separately observed namespace absence. Other
    metadata-only handles may defer deletion. No replacement, retry,
    pathname unlink, ACL repair or process action occurs.
    """
    _child_name(name)
    _require(name.endswith(".json"), "invalid_receipt_name")
    if type(expected_body) is not bytes or not 0 < len(expected_body) <= 64 * 1024:
        raise ValueError("Expected receipt body must be 1–65536 bytes")
    if (type(expected_evidence) is not WindowsPrivateHandleEvidence
            or expected_evidence.directory is not False):
        raise ValueError("Expected receipt evidence must identify a file")
    before = inspect_windows_private_handle(parent, directory=True)
    # FILE_GENERIC_READ | DELETE; no read/write/delete sharing.
    with _open_private_child(parent, name, directory=False, create=False,
                             access=0x00130089, share=0) as (handle, evidence):
        _require(evidence == expected_evidence, "receipt_identity_mismatch")
        observed = _read_verified_receipt(parent, handle, evidence, before)
        _require(observed == expected_body, "receipt_content_mismatch")
        kernel = getattr(C, "WinDLL")("kernel32", use_last_error=True)
        disposition = _bind(kernel, "SetFileInformationByHandle", W.BOOL,
                            W.HANDLE, C.c_int, C.c_void_p, W.DWORD)
        # FILE_DISPOSITION_INFO contains one BOOLEAN, not a Win32 BOOL.
        delete_on_close = C.c_ubyte(1)
        _require(disposition(handle, 4, C.byref(delete_on_close),
                             C.sizeof(delete_on_close)), "receipt_retirement_failed")
        # Only close the handle after successful disposition; never reopen or
        # mutate a potentially different object at this name.


def _root_path_parts(path: str) -> tuple[str, list[str]]:
    """Validate a bounded absolute DOS drive path without normalising it."""
    if (type(path) is not str or len(path) > 4096
            or re.match(r"^[A-Za-z]:\\", path) is None):
        raise WindowsPrivateStateError("invalid_root_path")
    parts = path[3:].split("\\")
    if not 1 <= len(parts) <= 64:
        raise WindowsPrivateStateError("invalid_root_path")
    for part in parts:
        try:
            units = len(part.encode("utf-16-le")) // 2
        except UnicodeEncodeError:
            raise WindowsPrivateStateError("invalid_root_path") from None
        if (not 1 <= units <= 255 or part.endswith((".", " "))
                or any(ord(ch) < 32 or ch in '<>:"/|?*' for ch in part)
                or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|"
                                r"COM[1-9¹²³]|LPT[1-9¹²³])",
                                part.split(".", 1)[0].rstrip(" "))):
            raise WindowsPrivateStateError("invalid_root_path")
    return path[:3], parts


def _namespace_directory(api: _Win32, handle: int) -> WindowsPrivateHandleEvidence:
    """Observe a local directory, without claiming its ACL is private."""
    _require(api.file_type(handle) == 1, "unsupported_object")
    info = _FileInfo()
    _require(api.file_info(handle, C.byref(info)), "identity_unknown")
    _require(not info.attributes & 0x0400, "reparse_point")
    _require(info.attributes & 0x0010, "wrong_object_kind")
    index = (int(info.index_high) << 32) | int(info.index_low)
    _require(index != 0, "identity_unknown")
    return WindowsPrivateHandleEvidence(int(info.volume), index, True)


def _close_root_handle(api: _Win32, handle: int) -> None:
    _require(api.close(handle), "root_close_failed")


def _drive_root(api: _Win32, drive: str) -> int:
    kernel = getattr(C, "WinDLL")("kernel32", use_last_error=True)
    drive_type = _bind(kernel, "GetDriveTypeW", W.UINT, W.LPCWSTR)
    _require(drive_type(drive) == 3, "unsupported_volume")  # DRIVE_FIXED
    open_file = _bind(kernel, "CreateFileW", W.HANDLE, W.LPCWSTR,
                      W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE)
    # List/traverse/read attributes and SYNCHRONIZE; no backup privilege
    # enabling, no DELETE access or share, no final reparse processing.
    handle = open_file(drive, 0x001000A1, 3, None, 3, 0x02200000, None)
    _require(handle and handle != C.c_void_p(-1).value, "root_open_failed")
    try:
        _namespace_directory(api, handle)
        flags, filesystem = W.DWORD(), C.create_unicode_buffer(64)
        _require(api.volume_info(handle, None, 0, None, None, C.byref(flags),
                                 filesystem, len(filesystem)), "volume_unknown")
        _require(flags.value & 8 and filesystem.value.upper() == "NTFS",
                 "unsupported_volume")
        final_path = _bind(kernel, "GetFinalPathNameByHandleW", W.DWORD,
                           W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD)
        buffer = C.create_unicode_buffer(256)
        length = final_path(handle, buffer, len(buffer), 1)  # VOLUME_NAME_GUID
        # A drive letter redirected to a subdirectory (e.g. SUBST) is not
        # a verified physical volume root. A network share has no volume GUID.
        _require(0 < length < len(buffer) and re.fullmatch(
            r"\\\\\?\\Volume\{[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\}\\",
            buffer.value, re.IGNORECASE), "unverified_volume_root")
        return int(handle)
    except BaseException:
        _require(api.close(handle), "root_close_failed")
        raise


@contextmanager
def open_windows_private_root(
    path: str, *, create: bool = False, initialize: bool = False,
    read_only: bool = False,
) -> Iterator[tuple[int, WindowsPrivateHandleEvidence]]:
    """Hold a verified private directory reached without reparse traversal.

    Accept only a bounded absolute local fixed-NTFS drive path. Hold the
    volume root and every ancestor with no delete sharing; open one literal
    component at a time. Intermediate directories must exist, need not be
    private, and are never created or repaired. Only the final component
    may be explicitly and exclusively created with a protected owner-only
    descriptor. Existing final directories must already satisfy the private
    handle contract. Explicit initialize=True opens the final component first
    and creates it only after a native missing-name observation under the same
    held parent. A concurrent creation collision fails closed; it is not
    retried. Read-only acquisition requests no write access on the final
    directory and cannot create or initialise it. No path-based fallback,
    ACL repair or cleanup of a failed
    creation. The returned handle is valid inside the context only.

    This pins a namespace for the operation; it does not establish exclusive
    service ownership, future path identity, or defence against privileged
    or same-user nonparticipants. A stricter filesystem or sharing policy
    can make the capability unavailable.
    """
    drive, parts = _root_path_parts(path)
    if type(create) is not bool:
        raise ValueError("create must be a boolean")
    if type(initialize) is not bool:
        raise ValueError("initialize must be a boolean")
    if type(read_only) is not bool:
        raise ValueError("read_only must be a boolean")
    if read_only and (create or initialize):
        raise ValueError("read_only cannot create or initialize")
    if create and initialize:
        raise ValueError("create and initialize are mutually exclusive")
    if os.name != "nt":
        raise WindowsPrivateStateError("unsupported_platform")
    api = _Win32()
    # Refuse impersonation before even an attempted creation.
    _current_sid(api)
    with ExitStack() as stack:
        parent = _drive_root(api, drive)
        stack.callback(_close_root_handle, api, parent)
        root_evidence = _namespace_directory(api, parent)
        ancestors = [(parent, root_evidence)]
        for part in parts[:-1]:
            parent = _relative_open(api, parent, part, directory=True,
                                    create=False, descriptor=None, access=0x001000A1)
            stack.callback(_close_root_handle, api, parent)
            observed = _namespace_directory(api, parent)
            _require(observed.volume_serial == root_evidence.volume_serial,
                     "namespace_identity_unknown")
            ancestors.append((parent, observed))
        # No DELETE access permits separate participating directory handles
        # while retaining no-delete sharing. Only the mutating path needs
        # final-directory write access; observation only needs list/traverse,
        # attributes, READ_CONTROL and SYNCHRONIZE.
        access = 0x001200A9 if read_only else 0x001201BF
        if not create:
            try:
                handle = _relative_open(api, parent, parts[-1], directory=True,
                                        create=False, descriptor=None, access=access)
            except WindowsPrivateObjectAbsent:
                if not initialize:
                    raise
                create = True
        if create:
            with _private_descriptor(api) as descriptor:
                handle = _relative_open(api, parent, parts[-1], directory=True,
                                        create=True, descriptor=descriptor, access=0x001201BF)
        stack.callback(_close_root_handle, api, handle)
        evidence = inspect_windows_private_handle(handle, directory=True)
        _require(evidence.volume_serial == root_evidence.volume_serial
                 and all(_namespace_directory(api, h) == expected
                         for h, expected in ancestors), "namespace_identity_unknown")
        yield handle, evidence


@dataclass(frozen=True)
class WindowsDistributionGuard:
    verification_path: str
    application_path: str
    native_image_path: str


@contextmanager
def guard_windows_distribution(path: str) -> Iterator[WindowsDistributionGuard]:
    """Pin a local NTFS file and its namespace through native image creation.

    Reuse the existing no-reparse/no-delete relative traversal. The final
    file additionally denies write sharing, including existing writers and
    writable mappings. Return an immutable volume-GUID verification path and
    native image identity, together with the original DOS application path.
    The latter is only usable with suspended-child identity verification.
    No file, ACL, or process is created or modified here.
    """
    drive, parts = _root_path_parts(path)
    if os.name != "nt":
        raise WindowsPrivateStateError("unsupported_platform")
    api = _Win32()
    _current_sid(api)
    kernel = getattr(C, "WinDLL")("kernel32", use_last_error=True)
    final_path = _bind(kernel, "GetFinalPathNameByHandleW", W.DWORD,
                       W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD)

    def volume_path(handle: int, flags: int = 1) -> str:
        buffer = C.create_unicode_buffer(32768)
        length = final_path(handle, buffer, len(buffer), flags)
        _require(0 < length < len(buffer), "namespace_identity_unknown")
        return buffer.value

    with ExitStack() as stack:
        parent = _drive_root(api, drive)
        stack.callback(_close_root_handle, api, parent)
        root = _namespace_directory(api, parent)
        prefix = volume_path(parent)
        ancestors = [(parent, root)]
        for part in parts[:-1]:
            parent = _relative_open(api, parent, part, directory=True,
                                    create=False, descriptor=None, access=0x001000A1)
            stack.callback(_close_root_handle, api, parent)
            evidence = _namespace_directory(api, parent)
            _require(evidence.volume_serial == root.volume_serial,
                     "namespace_identity_unknown")
            ancestors.append((parent, evidence))
        handle = _relative_open(api, parent, parts[-1], directory=False,
                                create=False, descriptor=None, access=0x00100089,
                                share=1)  # FILE_SHARE_READ only
        stack.callback(_close_root_handle, api, handle)
        info = _FileInfo()
        _require(api.file_type(handle) == 1 and api.file_info(handle, C.byref(info)),
                 "identity_unknown")
        _require(not info.attributes & (0x0400 | 0x0010) and info.links == 1
                 and (info.index_high or info.index_low)
                 and int(info.volume) == root.volume_serial, "unsafe_distribution")
        name = volume_path(handle)
        _require(name.casefold().startswith(prefix.casefold())
                 and name.rsplit("\\", 1)[-1].casefold() == parts[-1].casefold()
                 and all(_namespace_directory(api, h) == expected
                         for h, expected in ancestors), "namespace_identity_unknown")
        device_root = volume_path(ancestors[0][0], 2)
        device_name = volume_path(handle, 2)
        _require(re.fullmatch(r"\\Device\\HarddiskVolume[0-9]+\\?", device_root,
                              re.IGNORECASE) is not None
                 and device_name.startswith(device_root.rstrip("\\") + "\\")
                 and device_name.rsplit("\\", 1)[-1].casefold() == parts[-1].casefold(),
                 "namespace_identity_unknown")
        yield WindowsDistributionGuard(name, path, device_name)


class _StartupInfo(C.Structure):
    _fields_ = [
        ("cb", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR),
        ("title", W.LPWSTR), ("x", W.DWORD), ("y", W.DWORD),
        ("x_size", W.DWORD), ("y_size", W.DWORD),
        ("x_count", W.DWORD), ("y_count", W.DWORD),
        ("fill", W.DWORD), ("flags", W.DWORD), ("show", W.WORD),
        ("reserved_size", W.WORD), ("reserved_bytes", C.c_void_p),
        ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE),
    ]


class _ProcessInformation(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE),
                ("pid", W.DWORD), ("tid", W.DWORD)]


def launch_guarded_windows_image(
    guard: WindowsDistributionGuard, *, arguments: tuple[str, ...],
    cwd: str, environment: dict[str, str], before_resume: Callable[[], None],
    wait_for_exit: bool = False,
) -> int | None:
    """Launch one new suspended image; verify native identity before resuming.

    Call only while the distribution guard is held. CreateProcess rejects
    volume-GUID/device paths on tested Windows hosts. Use the explicit DOS
    application name only for suspended image creation, then require the
    OS-reported native image name to equal the pinned file's native name
    exactly before allowing its initial thread to run. Never use a shell,
    PATH search, elevation, inherited handles or retries. A rejected or
    cancelled suspended child is ours alone; terminate and wait on its
    creation handle, not a PID lookup. Successful interactive handoff never
    waits for or manages the resumed installer. The bounded wait option is
    solely for the disposable benign acceptance probe.
    """
    if os.name != "nt":
        raise WindowsPrivateStateError("unsupported_platform")
    kernel = getattr(C, "WinDLL")("kernel32", use_last_error=True)
    create = _bind(kernel, "CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR,
                   C.c_void_p, C.c_void_p, W.BOOL, W.DWORD, C.c_void_p,
                   W.LPCWSTR, C.POINTER(_StartupInfo), C.POINTER(_ProcessInformation))
    query = _bind(kernel, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE,
                  W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
    resume = _bind(kernel, "ResumeThread", W.DWORD, W.HANDLE)
    terminate = _bind(kernel, "TerminateProcess", W.BOOL, W.HANDLE, W.UINT)
    wait = _bind(kernel, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)
    exit_code = _bind(kernel, "GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))
    close = _bind(kernel, "CloseHandle", W.BOOL, W.HANDLE)
    startup = _StartupInfo()
    startup.cb = C.sizeof(startup)
    process = _ProcessInformation()
    command = C.create_unicode_buffer(subprocess.list2cmdline(
        [guard.application_path, *arguments]))
    # Explicit minimal Unicode environment, no inherited provider keys.
    env = C.create_unicode_buffer("\0".join(
        f"{key}={value}" for key, value in sorted(
            environment.items(), key=lambda item: item[0].casefold())) + "\0\0")
    before_resume()
    _require(create(guard.application_path, command, None, None, False,
                    0x00000404, env, cwd, C.byref(startup), C.byref(process)),
             "guarded_create_process_failed")
    resumed = False
    exited = False
    try:
        image = C.create_unicode_buffer(32768)
        size = W.DWORD(len(image))
        _require(query(process.process, 1, image, C.byref(size))
                 and image.value == guard.native_image_path,
                 "guarded_image_identity_mismatch")
        before_resume()
        _require(resume(process.thread) == 1, "guarded_resume_failed")
        resumed = True
        if wait_for_exit:
            _require(wait(process.process, 15000) == 0, "guarded_probe_timeout")
            exited = True
            code = W.DWORD()
            _require(exit_code(process.process, C.byref(code)), "guarded_probe_exit_unknown")
            return int(code.value)
        return None
    finally:
        try:
            if not resumed or (wait_for_exit and not exited):
                # Even if termination reports an already-exited process,
                # require an observed signalled handle before claiming cleanup.
                terminate(process.process, 1)
                _require(wait(process.process, 5000) == 0, "guarded_child_cleanup_failed")
        finally:
            close(process.thread)
            close(process.process)
