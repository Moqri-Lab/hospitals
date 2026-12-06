"""Runs the name functions from index.html in node (skipped when node is not installed)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HTML = (Path(__file__).resolve().parent.parent / "index.html").read_text()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def run_js(expression: str):
    code = HTML[HTML.index("const CASE={}"):HTML.index("let EXEMPT={}")]
    script = f"const f=new Function({json.dumps(code + ';return {nameCase,sharedWords}')})();console.log(JSON.stringify({expression}))"
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


@pytest.mark.parametrize("cms, file_name", [
    ("Connecticut Childrens Medical Center", "Connecticut Children's Medical Center"),
    ("St Johns Hospital", "St. John's Hospital"),
    ("Smith Mem Hosp", "Smith Memorial Hospital"),
    ("Mcleod Regional Medical Center-Pee Dee", "McLeod Regional Medical Center"),
    ("Houston Methodist Hospital", "Houston Methodist West Hospital"),
    ("", ""),
    ("Hospital", "Medical Center"),
    ("Childrens Hospital", "Children's Hospital"),
    ("Univ Hospital", "University Hospital"),
])
def test_names_that_match_are_not_flagged(cms, file_name):
    assert run_js(f"f.sharedWords({json.dumps(cms)},{json.dumps(file_name)})") >= 0.5


@pytest.mark.parametrize("cms, file_name", [
    ("Mercy Medical Ctr", "Saint Francis Hospital and Medical Center"),
    ("Siloam Springs Regional Hospital", "Freeman Neosho Hospital Inpatient Swing Bed"),
    ("Trinity Hospital", "Mountain Communities Healthcare District"),
    ("Mercy Regional Medical Center", "Saint Francis Regional Hospital"),
])
def test_names_that_share_nothing_are_flagged(cms, file_name):
    assert run_js(f"f.sharedWords({json.dumps(cms)},{json.dumps(file_name)})") < 0.5


def test_the_overlap_is_measured_against_the_shorter_name():
    assert run_js('f.sharedWords("Alpha Beta","Alpha Beta Gamma Delta")') == 1
    assert run_js('f.sharedWords("Alpha Beta","Alpha Gamma Delta")') == 0.5


def test_the_page_keeps_the_mc_capital_from_the_data():
    assert run_js('f.nameCase("McFarland Hospital")') == "McFarland Hospital"
    assert run_js('f.nameCase("Mcfarland Hospital")') == "McFarland Hospital"


def test_an_mc_acronym_is_not_split():
    assert run_js('f.nameCase("Mch Hospital")') == "MCH Hospital"


def test_a_short_mc_word_is_left_alone():
    assert run_js('f.nameCase("Mcab Hospital")') == "Mcab Hospital"
