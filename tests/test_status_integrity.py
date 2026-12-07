"""The maintained status snapshot has one unambiguous timestamp.

A status-page edit must update its heading and final line together; the check
does not require a fresh wall-clock date, only internally consistent evidence.
"""

from datetime import datetime
from pathlib import Path
import re


STATUS = Path(__file__).resolve().parents[1] / "STATUS.md"
STAMP = re.compile(r"^Last updated: (\d{4}-\d{2}-\d{2} \d{2}:\d{2})$")


def test_status_snapshot_has_matching_maintained_timestamps():
    lines = STATUS.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# modelito – Project Status"
    assert len(lines) >= 5
    assert STAMP.fullmatch(lines[2]) is not None, "Missing leading status timestamp"
    assert STAMP.fullmatch(lines[-1]) is not None, "Missing final status timestamp"
    assert lines[2] == lines[-1], "STATUS heading and final timestamp differ"
    assert sum(bool(STAMP.fullmatch(line)) for line in lines) == 2
    datetime.strptime(STAMP.fullmatch(lines[2]).group(1), "%Y-%m-%d %H:%M")
