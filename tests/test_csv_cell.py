"""Runs csvCell() from index.html in node (skipped when node is not installed)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HTML = (Path(__file__).resolve().parent.parent / "index.html").read_text()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def cells(values):
    code = re.search(r"const csvCell=[^\n]*\n", HTML).group(0)
    script = f"const c=new Function({json.dumps(code + ';return csvCell')})();console.log(JSON.stringify({json.dumps(values)}.map(c)))"
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


@pytest.mark.parametrize("value", ["=1+1", "+SUM(A1)", "-5", "@cmd", "\tx", "\rx", "  =2+2", " \t+1", "=a,b"])
def test_a_cell_that_could_run_as_a_formula_gets_a_leading_quote(value):
    out = cells([value])[0]
    assert out.lstrip('"').startswith("'")


@pytest.mark.parametrize("value, expected", [
    ("plain", "plain"), ("12-3456789", "12-3456789"), ("Smith, Jr.", '"Smith, Jr."'), ('say "hi"', '"say ""hi"""'),
    ("a;b", '"a;b"'), ("Main;=1+1", '"Main;=1+1"'), ("", ""), (None, ""), (42, "42"),
])
def test_other_cells_are_only_quoted_when_needed(value, expected):
    assert cells([value])[0] == expected
