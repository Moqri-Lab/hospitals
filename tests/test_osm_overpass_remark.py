"""A 200 OK Overpass answer can carry a "remark" error (a partial timeout) while still
returning a non-empty elements list that happens to match every hospital in a small
registry, so the existing row-count shrink guard does not catch it. osm() must treat
a remark as a failed request and retry instead of writing the partial match (#94)."""

import runpy
from pathlib import Path

import pandas as pd
import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "import_domain_leads.py"

FAKE_CMS = pd.DataFrame({
    "ccn": ["000001", "000002"],
    "name": ["Example Hospital", "Other Hospital"],
    "city": ["Springfield", "Shelbyville"],
    "state": ["IL", "IL"],
    "zip": ["62701", "62702"],
})

GOOD_ELEMENTS = [
    {"type": "node", "id": 1001, "tags": {"name": "Example Hospital", "website": "examplehospital.org",
                                           "addr:postcode": "62701"}},
    {"type": "node", "id": 1002, "tags": {"name": "Other Hospital", "website": "otherhospital.org",
                                           "addr:postcode": "62702"}},
]

EXISTING_CSV = ("ccn,osm_id,osm_name,osm_url,website,match_score\n"
                "000001,way/999,Old Example,url,old.org,0.9\n"
                "000002,way/998,Old Other,url,old2.org,0.9\n")


class FakeOverpassRemarkResp:
    """Elements match the registry fine, but a remark means the query only partly finished."""

    def raise_for_status(self):
        pass

    def json(self):
        return {"elements": GOOD_ELEMENTS,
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
    ns["osm"].__globals__["zip_centroids"] = lambda: {}
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeOverpassRemarkResp())
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: FAKE_CMS)
    monkeypatch.setattr("time.sleep", lambda s: None)

    with pytest.raises(SystemExit):
        ns["osm"]()
    assert existing.read_text() == EXISTING_CSV
