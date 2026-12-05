"""Negative controls for the installed-package source comparison."""

import importlib.util
from pathlib import Path

import pytest


_spec = importlib.util.spec_from_file_location(
    "check_built_package",
    Path(__file__).resolve().parents[1] / "scripts/check_built_package.py",
)
_checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_checker)


@pytest.fixture
def packages(tmp_path):
    source, installed = tmp_path / "source", tmp_path / "installed"
    for root in (source, installed):
        root.mkdir()
        (root / "__init__.py").write_bytes(b"x = 1\n")
        (root / "nested").mkdir()
        (root / "nested" / "helper.py").write_bytes(b"x = 2\n")
    return source, installed


def test_identical_installed_sources(packages):
    assert _checker.verify_sources(*packages) == 2


@pytest.mark.parametrize("kind", ["missing", "extra", "changed"])
def test_source_mismatch_is_rejected(packages, kind):
    source, installed = packages
    if kind == "missing":
        (installed / "nested" / "helper.py").unlink()
    elif kind == "extra":
        (installed / "extra.py").write_bytes(b"x = 3\n")
    else:
        (installed / "nested" / "helper.py").write_bytes(b"x = 3\n")
    with pytest.raises(RuntimeError, match=f"{kind}=\\["):
        _checker.verify_sources(source, installed)


def test_empty_source_is_rejected(tmp_path):
    with pytest.raises(RuntimeError, match="Source package is empty"):
        _checker.verify_sources(tmp_path, tmp_path)
