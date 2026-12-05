"""Exercise only test-owned installer shells and short-lived marker children.

The real BatLLM smoke wrapper runs a synthetic archive. No installer, pip,
network, Ollama, or user configuration is used. Linux subreaper mode lets this
one-shot harness adopt and reap its own orphaned fixture child after the shell
is killed; every cleanup signal is restricted to a child containing our nonce.
"""

from __future__ import annotations

import argparse
import ast
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import uuid


REPO: Path
VERSIONS = {
    "baseline": "6ec8314017bf94b841c4be1c3d5e3bc2586debd0",
    "current_main": "edcf9ac7f9f60fd840969f54903ede7c20b779a1",
    "pr94": "8727f018cd023ed17ca1158c984fd7253bc7fdc1",
}


def source_at(revision):
    return subprocess.check_output(
        ["git", "show", f"{revision}:src/util/packaging_smoke.py"],
        cwd=REPO, text=True,
    )


def load_module(label, revision):
    source = source_at(revision)
    syntax = ast.parse(source)
    helper = next(node for node in syntax.body
                  if isinstance(node, ast.FunctionDef) and node.name == "_run_installer_script")
    helper_source = ast.get_source_segment(source, helper)
    module = types.ModuleType(f"packaging_smoke_{label}")
    module.__file__ = f"{revision}:src/util/packaging_smoke.py"
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module, {
        "helper_sha256": hashlib.sha256(helper_source.encode()).hexdigest(),
        "helper_lines": [helper.lineno, helper.end_lineno],
    }


def add_file(archive, name, content):
    data = content.encode()
    entry = tarfile.TarInfo(name)
    entry.type = tarfile.REGTYPE
    entry.size = len(data)
    entry.mode = 0o644
    archive.addfile(entry, io.BytesIO(data))


def reap_owned_child(pid, nonce):
    """Wait briefly; if needed, kill only our nonce-bearing adopted child."""
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        reaped, status = os.waitpid(pid, os.WNOHANG)
        if reaped:
            return {"reaped_pid": reaped, "wait_status": status, "cleanup_signal": None}
        time.sleep(0.02)
    command = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    if nonce.encode() not in command:
        raise RuntimeError("Refusing to signal a process without this probe's nonce")
    os.kill(pid, signal.SIGKILL)
    reaped, status = os.waitpid(pid, 0)
    return {"reaped_pid": reaped, "wait_status": status, "cleanup_signal": "SIGKILL"}


def exercise(label, revision):
    module, details = load_module(label, revision)
    with tempfile.TemporaryDirectory(prefix="batllm-audit-descendant-") as tmp_raw:
        container = Path(tmp_raw)
        control = container / "control"
        control.mkdir()
        root = container / "synthetic-project"
        artifacts = root / "dist" / "releases"
        artifacts.mkdir(parents=True)
        (root / "VERSION").write_text("0.0.0-audit")
        bundle = "BatLLM-v0.0.0-audit-linux"
        artifact = artifacts / f"{bundle}.tar.gz"
        nonce = uuid.uuid4().hex
        child_source = '''import json, os, pathlib, sys, time
control = pathlib.Path(sys.argv[1])
nonce = sys.argv[2]
stage = pathlib.Path.cwd()
(control / "child.json").write_text(json.dumps({
    "pid": os.getpid(), "shell_pid": os.getppid(), "stage": str(stage), "nonce": nonce,
}))
time.sleep(2.0)
(control / "delayed-marker.json").write_text(json.dumps({
    "pid": os.getpid(), "parent_after_timeout": os.getppid(), "nonce": nonce,
    "stage_exists_when_marker_written": stage.exists(),
}))
'''
        # A command after the child prevents shell last-command exec optimisation.
        shell = (
            "#!/bin/bash\n"
            + shlex.quote(sys.executable) + " audit_child.py "
            + shlex.quote(str(control)) + " " + shlex.quote(nonce) + "\n"
            + "printf '%s' shell-finished >/dev/null\n"
        )
        with tarfile.open(artifact, "w:gz") as archive:
            add_file(archive, f"{bundle}/install-batllm.sh", shell)
            add_file(archive, f"{bundle}/audit_child.py", child_source)
        started = time.monotonic()
        errors = module.run_release_installer_smoke(root, timeout_seconds=0.5, artifact_key="linux_tgz")
        duration = time.monotonic() - started
        identity = json.loads((control / "child.json").read_text())
        pid = identity["pid"]
        cleanup = None
        try:
            stage = Path(identity["stage"])
            alive = os.waitpid(pid, os.WNOHANG) == (0, 0)
            assert alive, "Expected an adopted fixture child to survive the shell timeout"
            assert not stage.exists(), "Expected smoke TemporaryDirectory cleanup before return"
            marker = control / "delayed-marker.json"
            deadline = time.monotonic() + 3
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            observed = json.loads(marker.read_text())
            assert observed["nonce"] == nonce and observed["pid"] == pid
            assert observed["parent_after_timeout"] == os.getpid()
            assert observed["stage_exists_when_marker_written"] is False
            assert len(errors) == 1 and "installer timed out" in errors[0]
            assert duration < 1.5
            cleanup = reap_owned_child(pid, nonce)
            assert cleanup["wait_status"] == 0
            return {
                "version": label, "revision": revision, **details,
                "smoke_return_seconds": round(duration, 4), "errors": errors,
                "child_alive_after_smoke_return": alive,
                "staging_exists_after_smoke_return": stage.exists(),
                "delayed_marker": observed,
                "cleanup": cleanup,
            }
        finally:
            if cleanup is None:
                try:
                    reap_owned_child(pid, nonce)
                except ChildProcessError:
                    pass


def main():
    global REPO
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batllm-checkout", type=Path, required=True)
    REPO = parser.parse_args().batllm_checkout.resolve()
    if not sys.platform.startswith("linux"):
        raise SystemExit("This isolated descendant probe is Linux-only")
    # This one-shot harness starts no other long-running process. Adopt only its
    # fixture descendant so even the normal successful reproduction is reaped.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "Cannot enable fixture subreaper")
    results = []
    try:
        for label, revision in VERSIONS.items():
            result = exercise(label, revision)
            results.append(result)
            print(json.dumps(result), flush=True)
        assert len({result["helper_sha256"] for result in results}) == 1
        print(json.dumps({"all_fixture_children_reaped": True, "identical_timeout_helper": True,
                          "cases_reproduced": len(results)}), flush=True)
    finally:
        libc.prctl(36, 0, 0, 0, 0)


if __name__ == "__main__":
    main()
