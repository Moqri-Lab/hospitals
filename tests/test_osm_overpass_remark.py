"""A 200 OK Overpass answer can still carry a "remark" error (a partial timeout) while
returning a non-empty but incomplete elements list. osm() must treat that the same as
a failed request and retry, not accept the partial list as a real result (#94)."""

import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "import_domain_leads.py"
EXISTING_ROWS = 100
EXISTING_CSV = "ccn,osm_id\n" + "".join(f"{i:06d},way/{i}\n" for i in range(EXISTING_ROWS))


class FakeOverpassRemarkResp:
    """Elements are present, but a remark means the query only partly finished."""

    def raise_for_status(self):
        pass

    def json(self):
        return {"elements": [{"type": "node", "id": 1, "tags": {"name": "X", "website": "x.org"}}],
                "remark": 'runtime error: Query timed out in "query" at line 4 after 900 seconds.'}


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)


def test_osm_does_not_trust_elements_when_overpass_reports_an_error(monkeypatch, tmp_path):
    import requests
    existing = tmp_path / "osm_hospitals.csv"
    existing.write_text(EXISTING_CSV)

    ns = runpy.run_path(str(SCRIPT), run_name="loaded_for_test")
    ns["osm"].__globals__["REG_DIR"] = tmp_path
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeOverpassRemarkResp())
    monkeypatch.setattr("time.sleep", lambda s: None)

    with pytest.raises(SystemExit):
        ns["osm"]()
    assert existing.read_text() == EXISTING_CSV
