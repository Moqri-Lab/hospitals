"""Tests for GitHub Actions workflow invariants."""

import re
from pathlib import Path

import yaml

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def test_every_commit_step_has_an_identity() -> None:
    commit_re = re.compile(r"\bgit\s+commit\b")
    identity_re = re.compile(r"git\s+config\s+user\.name\b")

    for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        for job_name, job in (data.get("jobs") or {}).items():
            has_unconditional_identity = False
            for step in job.get("steps") or []:
                run_block = step.get("run") or ""
                has_if = "if" in step
                sets_identity = bool(identity_re.search(run_block))
                if sets_identity and not has_if:
                    has_unconditional_identity = True
                if commit_re.search(run_block):
                    assert has_unconditional_identity or sets_identity, (
                        f"{wf_path.name} ({job_name}) commits without an unconditional git user.name"
                    )
