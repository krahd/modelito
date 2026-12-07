"""Native Windows ACL fixtures confined to disposable pytest directories."""
import ctypes as C
from ctypes import wintypes as W
import os
import re
import subprocess
import sys

import pytest

from modelito._windows_private_state import (
    WindowsPrivateHandleEvidence,
    WindowsPrivateObjectAbsent,
    WindowsPrivateStateError,
    inspect_windows_private_handle,
    open_windows_private_child,
    open_windows_private_root,
    publish_windows_private_receipt,
    read_windows_private_receipt,
    retire_windows_private_receipt,
    try_windows_private_lock,
)


@pytest.mark.skipif(os.name == "nt", reason="non-Windows capability check")
def test_non_windows_fails_explicitly():
    with pytest.raises(WindowsPrivateStateError, match="unsupported_platform"):
        inspect_windows_private_handle(1, directory=True)


windows = pytest.mark.skipif(os.name != "nt", reason="native Windows ACL evidence")


class SecurityAttributes(C.Structure):
    _fields_ = [
        ("length", W.DWORD), ("descriptor", C.c_void_p), ("inherit", W.BOOL)
    ]


@pytest.fixture
def native():
    load = getattr(C, "WinDLL")
    kernel, security = load("kernel32", use_last_error=True), load("advapi32", use_last_error=True)

    def bind(dll, name, result, *arguments):
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = list(arguments), result
        return fn

    sid_result = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"])
    sid = re.search(rb"S-1-\d+(?:-\d+)+", sid_result)
    assert sid is not None
    sid_text = sid.group().decode("ascii")
    convert = bind(
        security, "ConvertStringSecurityDescriptorToSecurityDescriptorW", W.BOOL,
        W.LPCWSTR, W.DWORD, C.POINTER(C.c_void_p), C.POINTER(W.DWORD),
    )
    create_file = bind(
        kernel, "CreateFileW", W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD,
        C.POINTER(SecurityAttributes), W.DWORD, W.DWORD, W.HANDLE,
    )
    create_dir = bind(kernel, "CreateDirectoryW", W.BOOL,
                      W.LPCWSTR, C.POINTER(SecurityAttributes))
    close = bind(kernel, "CloseHandle", W.BOOL, W.HANDLE)
    get_dacl = bind(
        security, "GetSecurityDescriptorDacl", W.BOOL, C.c_void_p,
        C.POINTER(W.BOOL), C.POINTER(C.c_void_p), C.POINTER(W.BOOL),
    )
    set_security = bind(
        security, "SetSecurityInfo", W.DWORD, W.HANDLE, C.c_int, W.DWORD,
        C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p,
    )
    get_security = bind(
        security, "GetSecurityInfo", W.DWORD, W.HANDLE, C.c_int, W.DWORD,
        C.POINTER(C.c_void_p), C.POINTER(C.c_void_p), C.POINTER(C.c_void_p),
        C.POINTER(C.c_void_p), C.POINTER(C.c_void_p),
    )
    get_control = bind(
        security, "GetSecurityDescriptorControl", W.BOOL, C.c_void_p,
        C.POINTER(W.WORD), C.POINTER(W.DWORD),
    )
    free = bind(kernel, "LocalFree", C.c_void_p, C.c_void_p)

    def fixture(path, *, directory=False, dacl=None, unprotect=False, full_access=False,
                shared_directory=False):
        descriptor = C.c_void_p()
        if dacl is None:
            dacl = f"P(A;;FA;;;{sid_text})"
        sddl = f"O:{sid_text}D:{dacl}"
        assert convert(sddl, 1, C.byref(descriptor), None)
        attributes = SecurityAttributes(C.sizeof(SecurityAttributes), descriptor, False)
        try:
            if directory:
                assert create_dir(str(path), C.byref(attributes))
                access = (0x001F01FF if full_access else
                          0x00020080 | (0x00040000 if unprotect else 0))
                if shared_directory:
                    # Read/write/traverse and descriptor evidence, without DELETE,
                    # permit a second no-delete-share directory handle.
                    access = 0x001201BF
                handle = create_file(str(path), access, 3, None, 3,
                                     0x02200000, None)
            else:
                handle = create_file(str(path), 0x00020080, 3,
                                     C.byref(attributes), 1, 0x00200080, None)
            assert handle and handle != C.c_void_p(-1).value
            if unprotect:
                # Windows may protect an explicitly supplied DACL at creation.
                # Change only this empty disposable object, then read its actual
                # descriptor back to establish the fixture's precondition.
                try:
                    present, defaulted, acl = W.BOOL(), W.BOOL(), C.c_void_p()
                    assert get_dacl(descriptor, C.byref(present), C.byref(acl),
                                    C.byref(defaulted))
                    assert present.value and acl.value
                    assert set_security(handle, 1, 0x20000004, None, None, acl, None) == 0
                    observed = C.c_void_p()
                    try:
                        assert get_security(handle, 1, 4, None, None, None, None,
                                            C.byref(observed)) == 0
                        control, revision = W.WORD(), W.DWORD()
                        assert get_control(observed, C.byref(control), C.byref(revision))
                        assert control.value & 0x1000 == 0
                    finally:
                        if observed.value:
                            free(observed)
                except BaseException:
                    close(handle)
                    raise
            return int(handle)
        finally:
            free(descriptor)

    return sid_text, fixture, close


@windows
@pytest.mark.parametrize("directory", [True, False])
def test_native_protected_owner_only_object(native, tmp_path, directory):
    _, fixture, close = native
    handle = fixture(tmp_path / "private", directory=directory)
    try:
        evidence = inspect_windows_private_handle(handle, directory=directory)
        assert evidence.directory is directory and evidence.file_index > 0
        assert inspect_windows_private_handle(handle, directory=directory) == evidence
        # Inspection must not close or change the object.
        with pytest.raises(WindowsPrivateStateError, match="wrong_object_kind"):
            inspect_windows_private_handle(handle, directory=not directory)
    finally:
        assert close(handle)


@windows
@pytest.mark.parametrize("kind", ["everyone", "unprotected", "inheritance", "readonly"])
def test_native_nonprivate_or_unsupported_acl_is_rejected(native, tmp_path, kind):
    sid, fixture, close = native
    dacl = {
        "everyone": f"P(A;;FA;;;{sid})(A;;FR;;;WD)",
        "unprotected": f"(A;;FA;;;{sid})",
        "inheritance": f"P(A;OICI;FA;;;{sid})",
        "readonly": f"P(A;;FR;;;{sid})",
    }[kind]
    handle = fixture(tmp_path / "not-private", directory=True, dacl=dacl,
                     unprotect=kind == "unprotected")
    try:
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            inspect_windows_private_handle(handle, directory=True)
    finally:
        assert close(handle)


@windows
def test_native_hard_link_cannot_be_private_state(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "private"
    handle = fixture(path)
    try:
        os.link(path, tmp_path / "alias")
        with pytest.raises(WindowsPrivateStateError, match="hard_link"):
            inspect_windows_private_handle(handle, directory=False)
    finally:
        assert close(handle)


@windows
@pytest.mark.parametrize("handle", [0, -1, True, C.c_void_p(-1).value])
def test_invalid_native_handle_is_rejected(handle):
    with pytest.raises(WindowsPrivateStateError, match="invalid_handle"):
        inspect_windows_private_handle(handle, directory=False)


@pytest.mark.parametrize("name", [
    "", ".", "..", "../escape", r"..\escape", r"C:\private", "child:stream",
    "child.", "child ", "NUL", "con.txt", "COM1.lock", "LPT9", "x" * 129,
    "résumé", "a\0b",
])
def test_relative_name_validation_rejects_namespace_aliases(name):
    with pytest.raises(WindowsPrivateStateError, match="invalid_child_name"):
        with open_windows_private_child(1, name, directory=False, create=True):
            pytest.fail("invalid name opened")


@pytest.mark.parametrize("directory,create", [(1, False), (False, 1)])
def test_relative_flags_are_explicit_booleans(directory, create):
    with pytest.raises(ValueError, match="booleans"):
        with open_windows_private_child(1, "child", directory=directory, create=create):
            pytest.fail("invalid flags opened")


@windows
@pytest.mark.parametrize("directory", [True, False])
def test_native_relative_child_exclusive_create_and_reopen(native, tmp_path, directory):
    _, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        with open_windows_private_child(parent, "child", directory=directory, create=True) as (handle, evidence):
            assert evidence.directory is directory
            assert inspect_windows_private_handle(handle, directory=directory) == evidence
            assert (parent_path / "child").exists()
        with pytest.raises(WindowsPrivateStateError, match="child_open_failed"):
            with open_windows_private_child(parent, "child", directory=directory, create=True):
                pytest.fail("exclusive creation opened an existing object")
        with open_windows_private_child(parent, "child", directory=directory) as (_, reopened):
            assert reopened == evidence
        with pytest.raises(WindowsPrivateStateError):
            with open_windows_private_child(parent, "child", directory=not directory):
                pytest.fail("wrong object kind opened")
    finally:
        assert close(parent)


@windows
def test_native_relative_open_does_not_create_missing_child(native, tmp_path):
    _, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        with pytest.raises(WindowsPrivateStateError, match="child_open_failed"):
            with open_windows_private_child(parent, "missing", directory=False):
                pytest.fail("missing object opened")
        assert not (parent_path / "missing").exists()
    finally:
        assert close(parent)


@windows
def test_native_relative_child_rejects_broad_acl(native, tmp_path):
    sid, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        child = fixture(parent_path / "broad", dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
        assert close(child)
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            with open_windows_private_child(parent, "broad", directory=False):
                pytest.fail("broad ACL accepted")
    finally:
        assert close(parent)


@windows
def test_native_relative_child_rejects_nonprivate_parent(native, tmp_path):
    sid, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True,
                     dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
    try:
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            with open_windows_private_child(parent, "child", directory=False, create=True):
                pytest.fail("nonprivate parent accepted")
        assert not (parent_path / "child").exists()
    finally:
        assert close(parent)


@windows
def test_native_relative_child_rejects_hard_link(native, tmp_path):
    _, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        child = fixture(parent_path / "original")
        assert close(child)
        os.link(parent_path / "original", parent_path / "alias")
        with pytest.raises(WindowsPrivateStateError, match="hard_link"):
            with open_windows_private_child(parent, "alias", directory=False):
                pytest.fail("hard link accepted")
    finally:
        assert close(parent)


@windows
def test_native_relative_child_does_not_follow_junction(native, tmp_path):
    _, fixture, close = native
    parent_path, target = tmp_path / "parent", tmp_path / "target"
    parent = fixture(parent_path, directory=True, full_access=True)
    target_handle = fixture(target, directory=True)
    assert close(target_handle)
    link = parent_path / "junction"
    try:
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, capture_output=True)
        with pytest.raises(WindowsPrivateStateError):
            with open_windows_private_child(parent, "junction", directory=True):
                pytest.fail("junction followed")
        assert target.exists()
    finally:
        if link.exists():
            os.rmdir(link)
        assert close(parent)

@pytest.mark.skipif(os.name == "nt", reason="non-Windows capability check")
def test_private_lock_unavailable_without_native_platform():
    with pytest.raises(WindowsPrivateStateError, match="unsupported_platform"):
        with try_windows_private_lock(1, "lock"):
            pytest.fail("lock acquired on unsupported platform")


@windows
def test_native_private_lock_contends_and_releases_after_exception(native, tmp_path):
    _, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        with open_windows_private_child(parent, "lock", directory=False, create=True) as (_, evidence):
            pass
        with pytest.raises(RuntimeError, match="body failure"):
            with try_windows_private_lock(parent, "lock") as locked:
                assert locked == evidence
                with pytest.raises(WindowsPrivateStateError, match="lock_busy"):
                    with try_windows_private_lock(parent, "lock"):
                        pytest.fail("overlapping lock granted")
                raise RuntimeError("body failure")
        with try_windows_private_lock(parent, "lock") as locked:
            assert locked == evidence
        assert (parent_path / "lock").stat().st_size == 0
    finally:
        assert close(parent)


@windows
def test_native_private_lock_rejects_missing_and_nonprivate_sentinel(native, tmp_path):
    sid, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        with pytest.raises(WindowsPrivateStateError, match="child_open_failed"):
            with try_windows_private_lock(parent, "missing"):
                pytest.fail("missing sentinel locked")
        assert not (parent_path / "missing").exists()
        child = fixture(parent_path / "broad", dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
        assert close(child)
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            with try_windows_private_lock(parent, "broad"):
                pytest.fail("nonprivate sentinel locked")
    finally:
        assert close(parent)


@windows
def test_native_private_lock_excludes_another_process(native, tmp_path):
    _, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, shared_directory=True)
    # This opens a disposable fixture by path, not a production trusted-root
    # implementation. The child gets its own process token and file handles.
    script = """
import ctypes as C
from ctypes import wintypes as W
import sys
from modelito._windows_private_state import try_windows_private_lock, WindowsPrivateStateError
kernel = C.WinDLL("kernel32", use_last_error=True)
open_file = kernel.CreateFileW
open_file.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
open_file.restype = W.HANDLE
close = kernel.CloseHandle
close.argtypes = [W.HANDLE]
close.restype = W.BOOL
handle = open_file(sys.argv[1], 0x001201BF, 3, None, 3, 0x02200000, None)
assert handle and handle != C.c_void_p(-1).value, C.get_last_error()
try:
    try:
        with try_windows_private_lock(handle, "lock"):
            result = 0
    except WindowsPrivateStateError as exc:
        if exc.code != "lock_busy":
            raise
        result = 17
finally:
    assert close(handle)
sys.exit(result)
"""
    try:
        with open_windows_private_child(parent, "lock", directory=False, create=True):
            pass
        with try_windows_private_lock(parent, "lock"):
            blocked = subprocess.run([sys.executable, "-c", script, str(parent_path)],
                                     capture_output=True, timeout=15, check=False)
            assert blocked.returncode == 17, blocked.stderr
        acquired = subprocess.run([sys.executable, "-c", script, str(parent_path)],
                                  capture_output=True, timeout=15, check=False)
        assert acquired.returncode == 0, acquired.stderr
        assert (parent_path / "lock").stat().st_size == 0
    finally:
        assert close(parent)


@pytest.mark.parametrize("initialize", [None, 0, 1, "yes"])
def test_lock_initialization_requires_explicit_boolean(initialize):
    with pytest.raises(ValueError, match="initialize must be a boolean"):
        with try_windows_private_lock(1, "lock", initialize=initialize):
            pytest.fail("invalid initialization flag accepted")


@windows
def test_native_lock_initialization_is_idempotent_and_contends(native, tmp_path):
    _, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True) as first:
            assert (parent_path / "lock").exists()
            with pytest.raises(WindowsPrivateStateError, match="lock_busy"):
                with try_windows_private_lock(parent, "lock", initialize=True):
                    pytest.fail("overlapping initializer acquired lock")
            with pytest.raises(WindowsPrivateStateError, match="lock_busy"):
                with try_windows_private_lock(parent, "lock"):
                    pytest.fail("legacy lock opener acquired lock")
        with try_windows_private_lock(parent, "lock", initialize=True) as second:
            assert second == first
        with try_windows_private_lock(parent, "lock") as third:
            assert third == first
        assert (parent_path / "lock").stat().st_size == 0
    finally:
        assert close(parent)


@windows
def test_native_lock_initialization_preserves_existing_nonempty_sentinel(native, tmp_path):
    _, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        path = parent_path / "lock"
        child = fixture(path)
        assert close(child)
        path.write_bytes(b"do not overwrite")
        with open_windows_private_child(parent, "lock", directory=False) as (_, before):
            pass
        with pytest.raises(WindowsPrivateStateError, match="sentinel_not_empty"):
            with try_windows_private_lock(parent, "lock", initialize=True):
                pytest.fail("nonempty sentinel accepted")
        assert path.read_bytes() == b"do not overwrite"
        # Refusal must release its lock and preserve the original identity.
        with try_windows_private_lock(parent, "lock") as after:
            assert after == before
    finally:
        assert close(parent)


@windows
def test_native_lock_initialization_refuses_existing_broad_acl(native, tmp_path):
    sid, fixture, close = native
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        child = fixture(parent_path / "lock", dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
        assert close(child)
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            with try_windows_private_lock(parent, "lock", initialize=True):
                pytest.fail("nonprivate sentinel accepted")
        # No ACL repair and no replacement.
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            with open_windows_private_child(parent, "lock", directory=False):
                pytest.fail("existing ACL was changed")
    finally:
        assert close(parent)


@windows
def test_native_lock_initialization_rejects_unsafe_parent_and_hard_link(native, tmp_path):
    sid, fixture, close = native
    broad_path = tmp_path / "broad"
    broad = fixture(broad_path, directory=True, full_access=True,
                    dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
    try:
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            with try_windows_private_lock(broad, "lock", initialize=True):
                pytest.fail("unsafe parent accepted")
        assert not (broad_path / "lock").exists()
    finally:
        assert close(broad)
    parent_path = tmp_path / "parent"
    parent = fixture(parent_path, directory=True, full_access=True)
    try:
        child = fixture(parent_path / "original")
        assert close(child)
        os.link(parent_path / "original", parent_path / "lock")
        with pytest.raises(WindowsPrivateStateError, match="hard_link"):
            with try_windows_private_lock(parent, "lock", initialize=True):
                pytest.fail("hard-linked sentinel accepted")
        assert os.path.samefile(parent_path / "original", parent_path / "lock")
    finally:
        assert close(parent)

@pytest.mark.parametrize("name", ["../receipt.json", "a:stream.json", "receipt.tmp", "NUL.json"])
def test_receipt_publication_rejects_invalid_name(name):
    with pytest.raises(WindowsPrivateStateError, match="invalid_"):
        publish_windows_private_receipt(1, name, b"{}")


@pytest.mark.parametrize("body", [b"", b"x" * 65537, "{}", bytearray(b"{}")])
def test_receipt_publication_requires_bounded_bytes(body):
    with pytest.raises(ValueError, match="Receipt body"):
        publish_windows_private_receipt(1, "receipt.json", body)


@windows
def test_native_receipt_publication_preserves_bytes_and_identity(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    body = b'{"operation_id":"example"}\n'
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            evidence = publish_windows_private_receipt(parent, "receipt.json", body)
        assert (path / "receipt.json").read_bytes() == body
        assert not list(path.glob("receipt-*.tmp"))
        with open_windows_private_child(parent, "receipt.json", directory=False) as (_, reopened):
            assert reopened == evidence
    finally:
        assert close(parent)


@windows
def test_native_receipt_publication_never_replaces_existing_target(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            original = publish_windows_private_receipt(parent, "receipt.json", b"original")
            with pytest.raises(WindowsPrivateStateError, match="receipt_publication_failed"):
                publish_windows_private_receipt(parent, "RECEIPT.json", b"replacement")
        assert (path / "receipt.json").read_bytes() == b"original"
        with open_windows_private_child(parent, "receipt.json", directory=False) as (_, reopened):
            assert reopened == original
    finally:
        assert close(parent)


@windows
def test_native_receipt_publication_refuses_nonprivate_parent(native, tmp_path):
    sid, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, full_access=True,
                     dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
    try:
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
            publish_windows_private_receipt(parent, "receipt.json", b"{}")
        assert not list(path.iterdir())
    finally:
        assert close(parent)


@windows
def test_native_receipt_failure_before_rename_never_publishes(native, tmp_path, monkeypatch):
    from modelito import _windows_private_state as state
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)

    def refuse(_handle, _body):
        raise WindowsPrivateStateError("receipt_flush_failed")

    try:
        monkeypatch.setattr(state, "_write_receipt_bytes", refuse)
        with try_windows_private_lock(parent, "lock", initialize=True):
            with pytest.raises(WindowsPrivateStateError, match="receipt_flush_failed"):
                publish_windows_private_receipt(parent, "receipt.json", b"{}")
        assert not (path / "receipt.json").exists()
        leftovers = list(path.glob("receipt-*.tmp"))
        assert len(leftovers) == 1
        with open_windows_private_child(parent, leftovers[0].name, directory=False):
            pass
    finally:
        assert close(parent)


@pytest.mark.parametrize("name", ["../receipt.json", "a:stream.json", "receipt.tmp", "NUL.json"])
def test_receipt_read_rejects_invalid_name(name):
    with pytest.raises(WindowsPrivateStateError, match="invalid_"):
        read_windows_private_receipt(1, name)


@pytest.mark.skipif(os.name == "nt", reason="non-Windows capability check")
def test_receipt_read_unavailable_without_native_platform():
    with pytest.raises(WindowsPrivateStateError, match="unsupported_platform"):
        read_windows_private_receipt(1, "receipt.json")


@windows
@pytest.mark.parametrize("body", [b'{"operation_id":"example"}\n', b"x" * 65536])
def test_native_receipt_read_preserves_bytes_and_identity(native, tmp_path, body):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            evidence = publish_windows_private_receipt(parent, "receipt.json", body)
            assert read_windows_private_receipt(parent, "receipt.json") == (body, evidence)
        assert (path / "receipt.json").read_bytes() == body
    finally:
        assert close(parent)


@windows
@pytest.mark.parametrize("body", [b"", b"x" * 65537])
def test_native_receipt_read_rejects_invalid_size_without_mutation(native, tmp_path, body):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        child = fixture(path / "receipt.json")
        assert close(child)
        (path / "receipt.json").write_bytes(body)
        with try_windows_private_lock(parent, "lock", initialize=True):
            with pytest.raises(WindowsPrivateStateError, match="receipt_size_invalid"):
                read_windows_private_receipt(parent, "receipt.json")
        assert (path / "receipt.json").read_bytes() == body
    finally:
        assert close(parent)


@windows
def test_native_receipt_read_refuses_missing_broad_and_hard_link(native, tmp_path):
    sid, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            with pytest.raises(WindowsPrivateObjectAbsent, match="child_open_failed"):
                read_windows_private_receipt(parent, "missing.json")
            assert not (path / "missing.json").exists()
            child = fixture(path / "broad.json", dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
            assert close(child)
            with pytest.raises(WindowsPrivateStateError, match="dacl_not_private"):
                read_windows_private_receipt(parent, "broad.json")
            publish_windows_private_receipt(parent, "original.json", b"original")
            os.link(path / "original.json", path / "linked.json")
            with pytest.raises(WindowsPrivateStateError, match="hard_link"):
                read_windows_private_receipt(parent, "linked.json")
        assert os.path.samefile(path / "original.json", path / "linked.json")
    finally:
        assert close(parent)


@windows
def test_native_receipt_read_refuses_overlapping_writer(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            evidence = publish_windows_private_receipt(parent, "receipt.json", b"original")
            with (path / "receipt.json").open("r+b"):
                with pytest.raises(WindowsPrivateStateError, match="child_open_failed") as exc:
                    read_windows_private_receipt(parent, "receipt.json")
                assert not isinstance(exc.value, WindowsPrivateObjectAbsent)
            assert read_windows_private_receipt(parent, "receipt.json") == (b"original", evidence)
    finally:
        assert close(parent)


@pytest.mark.parametrize("body", [b"", b"x" * 65537, "not bytes"])
def test_receipt_retirement_rejects_invalid_expected_body(body):
    with pytest.raises(ValueError, match="Expected receipt body"):
        retire_windows_private_receipt(
            1, "receipt.json", expected_body=body,
            expected_evidence=WindowsPrivateHandleEvidence(1, 1, False),
        )


def test_receipt_retirement_rejects_directory_evidence():
    with pytest.raises(ValueError, match="Expected receipt evidence"):
        retire_windows_private_receipt(
            1, "receipt.json", expected_body=b"x",
            expected_evidence=WindowsPrivateHandleEvidence(1, 1, True),
        )


@pytest.mark.skipif(os.name == "nt", reason="non-Windows capability check")
def test_receipt_retirement_unavailable_without_native_platform():
    with pytest.raises(WindowsPrivateStateError, match="unsupported_platform"):
        retire_windows_private_receipt(
            1, "receipt.json", expected_body=b"x",
            expected_evidence=WindowsPrivateHandleEvidence(1, 1, False),
        )


@windows
def test_native_receipt_retirement_only_removes_verified_target(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            publish_windows_private_receipt(parent, "receipt.json", b"original")
            publish_windows_private_receipt(parent, "other.json", b"other")
            body, evidence = read_windows_private_receipt(parent, "receipt.json")
            retire_windows_private_receipt(
                parent, "receipt.json", expected_body=body, expected_evidence=evidence,
            )
            assert not (path / "receipt.json").exists()
            assert (path / "other.json").read_bytes() == b"other"
            assert (path / "lock").exists()
            publish_windows_private_receipt(parent, "receipt.json", b"new")
            assert (path / "receipt.json").read_bytes() == b"new"
    finally:
        assert close(parent)


@windows
def test_native_receipt_retirement_preserves_different_identity_or_bytes(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            evidence = publish_windows_private_receipt(parent, "receipt.json", b"original")
            other = publish_windows_private_receipt(parent, "other.json", b"original")
            with pytest.raises(WindowsPrivateStateError, match="receipt_identity_mismatch"):
                retire_windows_private_receipt(
                    parent, "receipt.json", expected_body=b"original", expected_evidence=other,
                )
            with pytest.raises(WindowsPrivateStateError, match="receipt_content_mismatch"):
                retire_windows_private_receipt(
                    parent, "receipt.json", expected_body=b"changed", expected_evidence=evidence,
                )
            assert read_windows_private_receipt(parent, "receipt.json") == (b"original", evidence)
            assert read_windows_private_receipt(parent, "other.json") == (b"original", other)
    finally:
        assert close(parent)


@windows
def test_native_receipt_retirement_refuses_overlapping_reader(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            evidence = publish_windows_private_receipt(parent, "receipt.json", b"original")
            with (path / "receipt.json").open("rb"):
                with pytest.raises(WindowsPrivateStateError, match="child_open_failed"):
                    retire_windows_private_receipt(
                        parent, "receipt.json", expected_body=b"original",
                        expected_evidence=evidence,
                    )
            assert read_windows_private_receipt(parent, "receipt.json") == (b"original", evidence)
    finally:
        assert close(parent)


@windows
def test_native_receipt_retirement_refuses_hard_link(native, tmp_path):
    _, fixture, close = native
    path = tmp_path / "parent"
    parent = fixture(path, directory=True, shared_directory=True)
    try:
        with try_windows_private_lock(parent, "lock", initialize=True):
            evidence = publish_windows_private_receipt(parent, "receipt.json", b"original")
            os.link(path / "receipt.json", path / "linked.json")
            with pytest.raises(WindowsPrivateStateError, match="hard_link"):
                retire_windows_private_receipt(
                    parent, "receipt.json", expected_body=b"original", expected_evidence=evidence,
                )
            assert os.path.samefile(path / "receipt.json", path / "linked.json")
    finally:
        assert close(parent)


@pytest.mark.parametrize("path", [
    "", "relative", r"C:relative", "C:\\", r"\\server\share\state",
    r"\\?\C:\state", r"\\.\C:\state", r"C:\a\..\state", r"C:\a\.\state",
    r"C:\a\\state", "C:\\a\\", r"C:/a", r"C:\a:stream", r"C:\CON.txt",
    r"C:\COM¹.log", r"C:\CONIN$", r"C:\a.\state", r"C:\a \state",
    "C:\\a\\\0", "C:\\" + "x" * 256, "C:\\" + "\ud800",
])
def test_private_root_refuses_ambiguous_paths(path):
    with pytest.raises(WindowsPrivateStateError, match="invalid_root_path"):
        with open_windows_private_root(path):
            pytest.fail("invalid path accepted")


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"create": 1}, "create must be a boolean"),
    ({"initialize": 1}, "initialize must be a boolean"),
    ({"create": True, "initialize": True}, "mutually exclusive"),
])
def test_private_root_creation_flag_is_explicit(kwargs, message):
    with pytest.raises(ValueError, match=message):
        with open_windows_private_root(r"C:\private", **kwargs):
            pytest.fail("implicit creation accepted")


@pytest.mark.skipif(os.name == "nt", reason="non-Windows capability check")
def test_private_root_is_unavailable_without_native_platform():
    with pytest.raises(WindowsPrivateStateError, match="unsupported_platform"):
        with open_windows_private_root(r"C:\private"):
            pytest.fail("root opened on unsupported platform")


@windows
def test_native_private_root_exclusive_creation_reopen_and_child_operations(tmp_path):
    # A space and a non-BMP character exercise literal UTF-16 component lengths.
    parent = tmp_path / "ordinary directory \U0001f642"
    parent.mkdir()
    path = parent / "private state"
    with open_windows_private_root(str(path), create=True) as (handle, first):
        assert inspect_windows_private_handle(handle, directory=True) == first
        with open_windows_private_root(str(path), initialize=True) as (_, second):
            assert first == second
        with try_windows_private_lock(handle, "lock", initialize=True):
            body = b'{"test":true}'
            published = publish_windows_private_receipt(handle, "test.json", body)
            assert read_windows_private_receipt(handle, "test.json") == (body, published)
            retire_windows_private_receipt(handle, "test.json", expected_body=body,
                                           expected_evidence=published)
        with pytest.raises(WindowsPrivateStateError) as exc:
            with open_windows_private_root(str(path), create=True):
                pytest.fail("exclusive creation reused an existing directory")
        assert not isinstance(exc.value, WindowsPrivateObjectAbsent)
    with open_windows_private_root(str(path)) as (_, reopened):
        assert reopened == first
    assert not (path / "test.json").exists()


@windows
def test_native_private_root_does_not_create_missing_ancestors(tmp_path):
    path = tmp_path / "missing" / "private"
    for kwargs in ({"create": True}, {"initialize": True}, {}):
        with pytest.raises(WindowsPrivateObjectAbsent):
            with open_windows_private_root(str(path), **kwargs):
                pytest.fail("missing ancestor created")
        assert not path.parent.exists()
    with pytest.raises(WindowsPrivateObjectAbsent):
        with open_windows_private_root(str(tmp_path / "absent")):
            pytest.fail("missing root created by read")
    assert not (tmp_path / "absent").exists()


@windows
def test_native_private_root_initialization_creates_only_missing_final(tmp_path):
    path = tmp_path / "private"
    with open_windows_private_root(str(path), initialize=True) as (handle, first):
        assert inspect_windows_private_handle(handle, directory=True) == first
    with open_windows_private_root(str(path), initialize=True) as (_, second):
        assert second == first
    assert path.is_dir()


@windows
def test_native_private_root_rejects_broad_final_acl(native, tmp_path):
    sid, fixture, close = native
    path = tmp_path / "broad"
    handle = fixture(path, directory=True, dacl=f"P(A;;FA;;;{sid})(A;;FR;;;WD)")
    assert close(handle)
    for initialize in (False, True):
        with pytest.raises(WindowsPrivateStateError, match="dacl_not_private") as exc:
            with open_windows_private_root(str(path), initialize=initialize):
                pytest.fail("nonprivate final directory accepted")
        assert not isinstance(exc.value, WindowsPrivateObjectAbsent)
    assert path.is_dir()


@windows
def test_native_private_root_rejects_intermediate_and_final_junction(native, tmp_path):
    _, fixture, close = native
    target = tmp_path / "target"
    handle = fixture(target, directory=True)
    assert close(handle)
    link = tmp_path / "junction"
    try:
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, capture_output=True)
        for path, create in [(link, False), (link / "private", True)]:
            with pytest.raises(WindowsPrivateStateError):
                with open_windows_private_root(str(path), create=create):
                    pytest.fail("junction accepted")
        assert target.is_dir() and not (target / "private").exists()
    finally:
        if link.exists():
            os.rmdir(link)


@pytest.mark.skipif(os.name != "nt", reason="Requires native NTFS sharing")
def test_distribution_guard_blocks_write_replace_and_parent_rename(tmp_path):
    from pathlib import Path
    from modelito._windows_private_state import guard_windows_distribution

    parent = tmp_path / "installer"
    parent.mkdir()
    asset = parent / "OllamaSetup.exe"
    asset.write_bytes(b"original synthetic installer bytes")
    replacement = tmp_path / "replacement.exe"
    replacement.write_bytes(b"untrusted replacement")
    with guard_windows_distribution(str(asset)) as guarded:
        assert guarded.verification_path.startswith("\\\\?\\Volume{")
        assert Path(guarded.verification_path).read_bytes() == asset.read_bytes()
        with pytest.raises(OSError):
            asset.write_bytes(b"changed")
        with pytest.raises(OSError):
            replacement.replace(asset)
        with pytest.raises(OSError):
            parent.rename(tmp_path / "renamed")
        assert Path(guarded.verification_path).read_bytes() == b"original synthetic installer bytes"
    replacement.replace(asset)
    assert asset.read_bytes() == b"untrusted replacement"


@pytest.mark.skipif(os.name != "nt", reason="Requires native NTFS sharing")
def test_distribution_guard_refuses_existing_writer_and_hard_link(tmp_path):
    from modelito._windows_private_state import (
        WindowsPrivateStateError, guard_windows_distribution,
    )

    asset = tmp_path / "OllamaSetup.exe"
    asset.write_bytes(b"synthetic")
    with asset.open("r+b"):
        with pytest.raises(WindowsPrivateStateError):
            with guard_windows_distribution(str(asset)):
                pytest.fail("A competing writer must prevent acquisition")
    os.link(asset, tmp_path / "alias.exe")
    with pytest.raises(WindowsPrivateStateError):
        with guard_windows_distribution(str(asset)):
            pytest.fail("A hard-linked asset must not be handed off")


@pytest.mark.skipif(os.name != "nt", reason="Requires native NTFS")
def test_distribution_guard_native_device_identity_is_same_held_file(tmp_path):
    from pathlib import Path
    from modelito._windows_private_state import guard_windows_distribution

    asset = tmp_path / "probe.exe"
    asset.write_bytes(b"synthetic")
    with guard_windows_distribution(str(asset)) as guarded:
        assert guarded.native_image_path.startswith("\\Device\\HarddiskVolume")
        assert Path(guarded.verification_path).read_bytes() == b"synthetic"
        with pytest.raises(OSError):
            asset.write_bytes(b"replaced")
