"""A bug in the cms-hpt.txt parser must cost one website, not the whole crawl.

crawl() reads each worker's result without a try, so an exception raised while parsing one
hospital's file used to end the run for every hospital. These tests make the parser raise on
one file and require the crawl to finish, with the error written to that website's row.
"""

import pandas as pd

from hpthub import discover, hpttxt, http

GOOD = (b"location-name: Good Hospital\nsource-page-url: https://good.org/prices\n"
        b"mrf-url: https://good.org/good.csv\ncontact-name: A\ncontact-email: a@good.org\n")
BAD = b"location-name: Bad Hospital\nmrf-url: https://bad.org/bad.csv\n"


def fetched(url, body):
    return http.Fetched(url=url, final_url=url, status=200, content_type="text/plain", content_length=len(body),
                        last_modified="", body=body, truncated=False)


def break_parser_on_bad(monkeypatch):
    real = hpttxt.parse

    def parse(text):
        if "Bad Hospital" in text:
            raise ValueError("tuple.index(x): x not in tuple")
        return real(text)

    monkeypatch.setattr(hpttxt, "parse", parse)


def test_parse_safely_returns_what_the_parser_returns():
    text = GOOD.decode()
    assert discover.parse_safely(text) == hpttxt.parse(text)


def test_parse_safely_turns_a_parser_error_into_a_fatal_issue(monkeypatch):
    break_parser_on_bad(monkeypatch)
    parsed = discover.parse_safely(BAD.decode())
    assert parsed.entries == [] and not parsed.ok
    assert parsed.issues == ["fatal: parser error (ValueError: tuple.index(x): x not in tuple)"]


def test_one_file_the_parser_fails_on_does_not_stop_the_crawl(monkeypatch):
    break_parser_on_bad(monkeypatch)
    bodies = {"https://good.org/cms-hpt.txt": GOOD, "https://bad.org/cms-hpt.txt": BAD}
    monkeypatch.setattr(http, "fetch_text", lambda sess, url, **kw: fetched(url, bodies[url]))

    dom, ent = discover.crawl(["good.org", "bad.org"], workers=2)

    rows = dom.set_index("domain")
    assert set(rows.index) == {"good.org", "bad.org"}
    assert bool(rows.loc["good.org", "found"]) and rows.loc["good.org", "n_entries"] == 1
    assert not bool(rows.loc["bad.org", "found"]) and rows.loc["bad.org", "n_entries"] == 0
    assert rows.loc["bad.org", "parse_issues"].startswith("fatal: parser error (ValueError")
    assert list(ent["domain"]) == ["good.org"] and list(ent["location_name"]) == ["Good Hospital"]


def test_the_archive_pass_also_survives_a_parser_error(monkeypatch):
    break_parser_on_bad(monkeypatch)
    reg = pd.DataFrame([{"ccn": "000001", "domains": "bad.org"}])
    dom = pd.DataFrame([{"domain": "bad.org", "access_issue": "refused automated access (HTTP 403)", "found": False,
                         "source": "", "url": "", "bytes": 0, "n_entries": 0, "parse_issues": ""}])
    monkeypatch.setattr(discover, "archived_copy", lambda sess, d: ("Internet Archive 2026", "https://web.archive.org/x", BAD))

    dom, ent = discover.archive_pass(reg, dom, pd.DataFrame())

    assert dom.loc[0, "parse_issues"].startswith("fatal: parser error (ValueError")
    assert not bool(dom.loc[0, "found"]) and dom.loc[0, "n_entries"] == 0 and len(ent) == 0
