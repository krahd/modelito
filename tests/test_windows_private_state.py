"""Native Windows ACL fixtures confined to disposable pytest directories."""
import ctypes as C
from ctypes import wintypes as W
import os
import re
import subprocess

import pytest

from modelito._windows_private_state import (
    WindowsPrivateStateError,
    inspect_windows_private_handle,
    open_windows_private_child,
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

    def fixture(path, *, directory=False, dacl=None, unprotect=False, full_access=False):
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
