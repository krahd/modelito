"""Check an installed Modelito wheel against this exact source checkout.

Run with the wheel environment's Python in isolated mode (-I).
No SDK credentials, service calls or installation of Ollama are required.
"""

import importlib
from importlib.metadata import distribution
from pathlib import Path
import sys


def python_sources(root: Path) -> dict[str, bytes]:
    """Return the package's Python source files, excluding bytecode."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*.py")
        if path.is_file()
    }


def verify_sources(source: Path, installed: Path) -> int:
    expected = python_sources(source)
    actual = python_sources(installed)
    if not expected:
        raise RuntimeError("Source package is empty")
    missing = sorted(expected.keys() - actual.keys())
    extra = sorted(actual.keys() - expected.keys())
    different = sorted(
        name for name in expected.keys() & actual.keys()
        if expected[name] != actual[name]
    )
    if missing or extra or different:
        raise RuntimeError(
            f"Wheel source mismatch: missing={missing}; extra={extra}; changed={different}"
        )
    return len(expected)


def main() -> None:
    import tomllib

    checkout = Path(__file__).resolve().parents[1]
    if not sys.flags.isolated or sys.prefix == sys.base_prefix:
        raise RuntimeError("Use an isolated (-I) fresh wheel virtual environment")
    package = importlib.import_module("modelito")
    installed = Path(package.__file__).resolve().parent
    prefix = Path(sys.prefix).resolve()
    if installed.is_relative_to(checkout) or not installed.is_relative_to(prefix):
        raise RuntimeError(f"Modelito was not imported from the wheel environment: {installed}")
    metadata = distribution("modelito")
    if Path(metadata.locate_file("modelito")).resolve() != installed:
        raise RuntimeError("Distribution metadata does not match imported package")
    with (checkout / "pyproject.toml").open("rb") as file:
        expected_version = tomllib.load(file)["project"]["version"]
    if package.__version__ != expected_version or metadata.version != expected_version:
        raise RuntimeError("Installed package version does not match source")
    count = verify_sources(checkout / "modelito", installed)
    catalogue = Path("data", "ollama_remote_timeout_catalog.json")
    if (installed / catalogue).read_bytes() != (checkout / "modelito" / catalogue).read_bytes():
        raise RuntimeError("Installed timeout catalogue differs from the release source")

    runtime = importlib.import_module("modelito.runtime")
    resources = importlib.import_module("modelito.resources")
    for name in ("Client", "ChatOptions", "Response", "OpenAIResponsesProvider"):
        if not hasattr(package, name):
            raise RuntimeError(f"Missing candidate export: {name}")
    for name in (
        "inspect", "prepare", "start", "stop", "inspect_installation",
        "plan_installation", "verify_installation",
    ):
        if not callable(getattr(runtime.RuntimeManager, name, None)):
            raise RuntimeError(f"Missing runtime operation: {name}")
    recording = importlib.import_module("modelito.recording")
    for name in ("TypedRecordingProvider", "TypedReplayProvider"):
        if not callable(getattr(recording, name, None)):
            raise RuntimeError(f"Missing typed recording export: {name}")
    for route in ("anthropic-messages", "gemini-generate-content"):
        if package.get_provider_capabilities(route) != frozenset({"typed_chat"}):
            raise RuntimeError(f"Unexpected hosted typed capability: {route}")
    if not resources.portable_model_variants():
        raise RuntimeError("Missing curated model catalogue")
    if package.ChatOptions().capture_reasoning:
        raise RuntimeError("Reasoning capture unexpectedly enabled")
    print(f"Verified installed Modelito {metadata.version}: {count} Python source files")


if __name__ == "__main__":
    main()
