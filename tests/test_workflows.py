"""Tests for GitHub Actions workflow invariants."""

import re
from pathlib import Path

import yaml

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def test_no_commit_step_swallows_failure() -> None:
    pattern = re.compile(r"git\s+commit[^\n]*\|\|\s*exit\s+0")
    offenders: list[str] = []

    for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        for job in (data.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                run_block = step.get("run") or ""
                if pattern.search(run_block):
                    offenders.append(f"{wf_path.name}:{step.get('name', '<unnamed>')}")

    assert offenders == [], f"Commit steps swallowing failures: {offenders}"
