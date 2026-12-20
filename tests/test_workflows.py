"""Tests for GitHub Actions workflow invariants."""

import re
from pathlib import Path

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def test_no_commit_step_swallows_failure() -> None:
    pattern = re.compile(r"git\s+commit[^\n]*\|\|\s*exit\s+0")
    offenders: list[str] = [
        wf_path.name
        for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml"))
        if pattern.search(wf_path.read_text(encoding="utf-8"))
    ]

    assert offenders == [], f"Commit steps swallowing failures: {offenders}"
