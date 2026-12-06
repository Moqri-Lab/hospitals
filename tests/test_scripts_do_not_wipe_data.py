"""A failed download must leave the committed dataset alone (scripts irs990_schedule_h, fac_audits, exempt_eins)."""

import runpy
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
DATASET = "ein,a\n" + "".join(f"{i:09d},x\n" for i in range(20))


class Failing:
    """A response that says the server failed."""
    status_code = 503
    ok = False
    text = "RETURN_TYPE,XML_BATCH_ID,OBJECT_ID\n"
    headers = {}

    def raise_for_status(self):
        pass

    def json(self):
        return []


class Session:
    def __init__(self, *a, **k):
        self.headers = {}

    def get(self, *a, **k):
        return Failing()


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)


@pytest.fixture
def existing(tmp_path):
    out = tmp_path / "dataset.csv"
    out.write_text(DATASET)
    return out


def load(monkeypatch, name, out):
    import requests
    monkeypatch.setattr(requests, "Session", Session)
    monkeypatch.setattr("time.sleep", lambda s: None)
    ns = runpy.run_path(str(SCRIPTS / name), run_name="loaded_for_test")
    # run_path returns a copy of the globals; the functions keep the originals, so patch those
    ns["main"].__globals__["OUT"] = out
    return ns


def test_exempt_eins_keeps_the_file_when_every_download_fails(monkeypatch, existing):
    ns = load(monkeypatch, "exempt_eins.py", existing)
    with pytest.raises(SystemExit):
        ns["main"]()
    assert existing.read_text() == DATASET


def test_fac_audits_keeps_the_file_when_every_request_fails(monkeypatch, existing):
    ns = load(monkeypatch, "fac_audits.py", existing)
    with pytest.raises(SystemExit):
        ns["main"]()
    assert existing.read_text() == DATASET


def test_irs990_keeps_the_file_when_the_index_has_no_returns(monkeypatch, existing):
    ns = load(monkeypatch, "irs990_schedule_h.py", existing)
    with pytest.raises(SystemExit):
        ns["main"](["2025"])
    assert existing.read_text() == DATASET


def test_a_script_still_writes_when_the_file_does_not_exist_yet(monkeypatch, tmp_path):
    ns = load(monkeypatch, "irs990_schedule_h.py", tmp_path / "new.csv")
    ns["main"](["2025"])
    assert (tmp_path / "new.csv").read_text().startswith("ein,filer_name")
