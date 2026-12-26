"""Tests for the S3 downloader (#134), against a mocked S3 (moto) and mocked hospital servers."""
import csv
import gzip
import hashlib
import io
import os
from unittest.mock import patch

import pytest
import requests

boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")

from hpthub import cli, s3_download as s3d  # noqa: E402

BUCKET = "test-bucket"


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    mrfs = tmp_path / "hospital_mrfs.csv"
    mrfs.write_text(
        "ccn,match_status,mrf_url,mrf_format,mrf_filename,mrf_bytes,match_score\n"
        "220001,matched,https://a.org/files/a_standardcharges.csv,csv,,1000,0.912\n"
        "220001,matched,https://a.org/files/a_standardcharges.csv,csv,,1000\n"     # duplicate row
        "220001,low-confidence,https://wrong.org/x.csv,csv,,\n"                   # not matched
        "220002,matched-sole,https://b.org/download?id=7,json,b%20prices.json,\n"  # name from server
        "220003,matched,https://shared.org/system.csv,csv,,\n"                    # one link, two CCNs
        "220004,matched-city,https://shared.org/system.csv,csv,,\n"
        "220005,matched,https://c.org/dup/prices.csv,csv,,\n"                     # same name twice
        "220005,matched,https://c.org/other/prices.csv,csv,,\n"
        "050001,matched,https://ca.org/ca.csv,csv,,\n"
        "673055,matched,https://nam02.safelinks.protection.outlook.com/?url=https%3A%2F%2Fx.org%2Fp.csv&data=05%7Cjane%40x.org,csv,,\n"
        "673056,matched,https://x.org/files/prices.csv?sent_to=jane%40x.org,csv,,\n",
        encoding="utf-8")
    catalog_csv = tmp_path / "catalog.csv"
    catalog_csv.write_text("ccn,mrf_url,txt_check\n220001,https://a.org/files/a_standardcharges.csv,pass\n",
                           encoding="utf-8")
    monkeypatch.setattr(s3d, "CATALOG_FILE", catalog_csv)
    hosp = tmp_path / "hospitals.csv"
    hosp.write_text("ccn,state\n220001,MA\n220002,MA\n220003,MA\n220004,MA\n220005,MA\n050001,CA\n"
                    "673055,TX\n673056,TX\n",
                    encoding="utf-8")
    monkeypatch.setattr(s3d, "MRF_FILE", mrfs)
    monkeypatch.setattr(s3d, "HOSPITALS_FILE", hosp)
    return mrfs


@pytest.fixture
def s3():
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=BUCKET)
        yield client


def response(status, body=b"", headers=None, url="https://a.org/file"):
    r = requests.Response()
    r.status_code = status
    r.raw = io.BytesIO(body)
    r.url = url
    r.headers.update(headers or {})
    return r


@pytest.fixture
def http():
    """Map URL -> response factory; records every URL requested."""
    routes, calls = {}, []

    def send(self, request, **kwargs):
        calls.append(request.url)
        make = routes.get(request.url)
        return make() if make else response(404, url=request.url)

    with patch.object(requests.Session, "send", send):
        yield routes, calls


def objects(s3):
    return sorted(o["Key"] for o in s3.list_objects_v2(Bucket=BUCKET).get("Contents", []))


def manifest(s3):
    body = s3.get_object(Bucket=BUCKET, Key="mrf/manifest.csv")["Body"].read().decode()
    return {(r["ccn"], r["mrf_url"]): r for r in csv.DictReader(io.StringIO(body))}


CATALOG = {"catalog_commit": "abc123", "catalog_has_local_changes": False,
           "catalog_built_at": "2026-12-21T17:14:39+00:00"}


def run(items, s3, **kw):
    kw.setdefault("catalog", CATALOG)
    return s3d.run(items, s3=s3, bucket=BUCKET, log=lambda *_: None, **kw)


def put(s3, key, body=b"x"):
    s3.put_object(Bucket=BUCKET, Key=key, Body=body)


# --------------------------------------------------------------------------- planning

def test_plan_keeps_matched_links_once_and_lays_out_keys(catalog):
    keys = [i.key for i in s3d.plan()]
    assert keys == [
        "mrf/CA/050001/ca.csv.gz",
        "mrf/MA/220001/a_standardcharges.csv.gz",
        "mrf/MA/220002/b_prices.json.gz",
        "mrf/MA/220003/system.csv.gz",
        "mrf/MA/220004/system.csv.gz",
        "mrf/MA/220005/prices.csv.gz",
        "mrf/MA/220005/prices_" + hashlib.sha256(b"https://c.org/other/prices.csv").hexdigest()[:8] + ".csv.gz",
    ]


def test_plan_filters_by_state_ccn_and_limit(catalog):
    assert {i.state for i in s3d.plan(states=["ma"])} == {"MA"}
    assert [i.ccn for i in s3d.plan(ccns=["050001", "220002"])] == ["050001", "220002"]
    assert len(s3d.plan(states=["MA"], limit=2)) == 2
    assert s3d.plan(states=["NY"]) == []


def test_file_name_falls_back_to_ccn_and_hash():
    url = "https://x.org/"
    assert s3d.file_name(url, "csv", "220001") == f"220001_{hashlib.sha256(url.encode()).hexdigest()[:16]}.csv"
    assert s3d.file_name("https://x.org/a%20b(1).csv", "csv", "1") == "a_b_1_.csv"


def test_links_that_could_carry_an_email_are_left_out(catalog):
    skipped = []
    ccns = {i.ccn for i in s3d.plan(skipped=skipped)}
    assert "673055" not in ccns and "673056" not in ccns
    assert sorted(c for c, _ in skipped) == ["673055", "673056"]
    assert "wrapper link" in dict(skipped)["673055"] and "email address" in dict(skipped)["673056"]


def test_excluded_ccns_are_left_out(catalog):
    assert "220001" not in {i.ccn for i in s3d.plan(states=["MA"], exclude_ccns=["220001"])}


# --------------------------------------------------------------------------- uploads

def test_small_file_is_gzipped_with_checksum_and_manifest(catalog, s3, http):
    routes, _ = http
    body = b"description,code,gross\n" + b"x,1,2.00\n" * 1000
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(
        200, body, {"Content-Type": "text/csv", "Content-Length": str(len(body))})

    [result] = run(s3d.plan(ccns=["220001"]), s3)

    assert result.status == "uploaded"
    obj = s3.get_object(Bucket=BUCKET, Key="mrf/MA/220001/a_standardcharges.csv.gz")
    assert gzip.decompress(obj["Body"].read()) == body
    assert obj["Metadata"]["sha256"] == hashlib.sha256(body).hexdigest()
    row = manifest(s3)[("220001", "https://a.org/files/a_standardcharges.csv")]
    assert row["status"] == "uploaded" and row["http_status"] == "200"
    assert int(row["bytes"]) == len(body) and 0 < int(row["gz_bytes"]) < len(body)
    assert row["sha256"] == hashlib.sha256(body).hexdigest()
    assert (row["match_status"], row["match_score"], row["txt_check"]) == ("matched", "0.912", "pass")
    assert row["catalog_commit"] == "abc123"


def test_each_run_is_recorded_with_its_catalog_in_snapshot_json(catalog, s3, http):
    import json
    routes, _ = http
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(200, b"a,b\n", {"Content-Type": "text/csv"})
    run(s3d.plan(ccns=["220001"]), s3, selection={"ccn": ["220001"]})
    run(s3d.plan(ccns=["220001"]), s3, selection={"ccn": ["220001"]})

    doc = json.loads(s3.get_object(Bucket=BUCKET, Key="mrf/snapshot.json")["Body"].read())
    assert len(doc["runs"]) == 2
    assert doc["latest"]["catalog_commit"] == "abc123"
    assert doc["latest"]["catalog_built_at"] == "2026-12-21T17:14:39+00:00"
    assert doc["latest"]["selection"] == {"ccn": ["220001"]} and doc["latest"]["counts"] == {"skipped": 1}


def test_catalog_info_names_the_commit_that_last_changed_the_links():
    info = s3d.catalog_info()
    assert set(info) == {"catalog_commit", "catalog_has_local_changes", "catalog_built_at"}
    assert info["catalog_commit"] == "" or len(info["catalog_commit"]) == 40


def test_summary_flags_files_over_the_dataverse_limit(catalog, s3, http, monkeypatch):
    monkeypatch.setattr(s3d, "DATAVERSE_FILE_LIMIT", 10)
    routes, _ = http
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(200, os.urandom(500), {"Content-Type": "text/csv"})
    text = s3d.summary(run(s3d.plan(ccns=["220001"]), s3), skipped=[("673055", "x")])
    assert "OVER 2.5 GB after gzip" in text and "mrf/MA/220001/a_standardcharges.csv.gz" in text
    assert "Left out 1 link(s) that could carry an email address (#101): 673055" in text


# --------------------------------------------------------------------------- prune

def test_prune_removes_wrong_matches_from_s3_and_the_manifest(catalog, s3, http):
    routes, _ = http
    for url in ("https://a.org/files/a_standardcharges.csv", "https://b.org/download?id=7"):
        routes[url] = lambda: response(200, b"a,b\n", {"Content-Type": "text/csv"})
    run(s3d.plan(states=["MA"], ccns=["220001", "220002"]), s3)
    put(s3, "mrf/CA/050001/ca.csv.gz")                     # another state: must stay

    keep = s3d.plan(states=["MA"], exclude_ccns=["220002"])
    removed = s3d.prune(keep, s3=s3, bucket=BUCKET, states=["MA"], log=lambda *_: None)

    assert removed == ["mrf/MA/220002/b_prices.json.gz"]
    assert "mrf/MA/220002/b_prices.json.gz" not in objects(s3)
    assert "mrf/CA/050001/ca.csv.gz" in objects(s3) and "mrf/MA/220001/a_standardcharges.csv.gz" in objects(s3)
    assert {c for c, _ in manifest(s3)} == {"220001"}


def test_prune_dry_run_changes_nothing(catalog, s3, http):
    routes, _ = http
    routes["https://b.org/download?id=7"] = lambda: response(200, b"a,b\n", {"Content-Type": "text/csv"})
    run(s3d.plan(ccns=["220002"]), s3)

    removed = s3d.prune(s3d.plan(states=["MA"], exclude_ccns=["220002"]), s3=s3, bucket=BUCKET,
                        states=["MA"], dry_run=True, log=lambda *_: None)

    assert removed == ["mrf/MA/220002/b_prices.json.gz"]
    assert "mrf/MA/220002/b_prices.json.gz" in objects(s3) and ("220002", "https://b.org/download?id=7") in manifest(s3)


def test_prune_also_drops_failed_rows_for_excluded_hospitals(catalog, s3, http):
    routes, _ = http
    routes["https://b.org/download?id=7"] = lambda: response(429)
    run(s3d.plan(ccns=["220002"]), s3)

    s3d.prune(s3d.plan(states=["MA"], exclude_ccns=["220002"]), s3=s3, bucket=BUCKET, states=["MA"],
              log=lambda *_: None)

    assert ("220002", "https://b.org/download?id=7") not in manifest(s3)


def test_prune_cannot_be_combined_with_ccn_or_limit(catalog, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)     # CI sets it; the check must not depend on it
    for extra in (["--ccn", "220001"], ["--limit", "3"]):
        with pytest.raises(SystemExit, match="cannot be combined"):
            cli.main(["s3-download", "--state", "MA", "--prune", *extra])


def test_large_file_uses_multipart_upload(catalog, s3, http, monkeypatch):
    monkeypatch.setattr(s3d, "PART_SIZE", 5 * 1024 * 1024)
    body = os.urandom(12 * 1024 * 1024)                       # incompressible: three parts
    routes, _ = http
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(200, body, {"Content-Type": "text/csv"})

    [result] = run(s3d.plan(ccns=["220001"]), s3)

    assert result.status == "uploaded"
    data = s3.get_object(Bucket=BUCKET, Key="mrf/MA/220001/a_standardcharges.csv.gz")["Body"].read()
    assert gzip.decompress(data) == body
    assert result.gz_bytes == len(data)
    assert manifest(s3)[("220001", "https://a.org/files/a_standardcharges.csv")]["sha256"] == \
        hashlib.sha256(body).hexdigest()
    assert not s3.list_multipart_uploads(Bucket=BUCKET).get("Uploads")


def test_a_rerun_skips_files_already_in_s3(catalog, s3, http):
    routes, calls = http
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(200, b"a,b\n1,2\n", {"Content-Type": "text/csv"})
    run(s3d.plan(ccns=["220001"]), s3)
    calls.clear()

    [result] = run(s3d.plan(ccns=["220001"]), s3)

    assert result.status == "skipped" and calls == []
    assert result.sha256 == hashlib.sha256(b"a,b\n1,2\n").hexdigest()


def test_a_shared_link_is_downloaded_once_and_copied(catalog, s3, http):
    routes, calls = http
    routes["https://shared.org/system.csv"] = lambda: response(200, b"a,b\n1,2\n", {"Content-Type": "text/csv"})

    results = run(s3d.plan(ccns=["220003", "220004"]), s3)

    assert calls == ["https://shared.org/system.csv"]
    assert sorted(r.status for r in results) == ["copied", "uploaded"]
    assert objects(s3) == ["mrf/MA/220003/system.csv.gz", "mrf/MA/220004/system.csv.gz", "mrf/manifest.csv",
                           "mrf/snapshot.json"]
    rows = manifest(s3)
    assert rows[("220003", "https://shared.org/system.csv")]["sha256"] == \
        rows[("220004", "https://shared.org/system.csv")]["sha256"]


# --------------------------------------------------------------------------- blocks and failures

@pytest.mark.parametrize("status,headers,body,message", [
    (403, {"Server": "cloudflare"}, b"", "refused automated access (HTTP 403, Cloudflare)"),
    (429, {}, b"", "rate-limited (HTTP 429)"),
    (200, {"Content-Type": "text/html"}, b"<html>", "returned a web page (HTML) instead of a price file"),
    (200, {"Content-Type": "text/csv"}, b"  <!DOCTYPE html><title>Just a moment", "returned a web page"),
    (403, {"cf-mitigated": "challenge"}, b"", "blocked by a Cloudflare challenge (HTTP 403)"),
])
def test_blocks_are_recorded_and_nothing_is_saved(catalog, s3, http, status, headers, body, message):
    routes, _ = http
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(status, body, headers)

    [result] = run(s3d.plan(ccns=["220001"]), s3)

    assert result.status == "failed" and result.error.startswith(message)
    assert objects(s3) == ["mrf/manifest.csv", "mrf/snapshot.json"]
    row = manifest(s3)[("220001", "https://a.org/files/a_standardcharges.csv")]
    assert row["status"] == "failed" and row["s3_key"] == "" and row["error"].startswith(message)


def test_redirect_to_a_bot_check_page_is_a_block(catalog, s3, http):
    routes, _ = http
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(
        200, b"ok", {"Content-Type": "text/plain"}, url="https://validate.perfdrive.com/?ssa=1")

    [result] = run(s3d.plan(ccns=["220001"]), s3)

    assert result.error == "redirected to a bot-check page (validate.perfdrive.com)"


def test_a_truncated_download_leaves_no_object_or_open_upload(catalog, s3, http, monkeypatch):
    monkeypatch.setattr(s3d, "PART_SIZE", 5 * 1024 * 1024)
    body = os.urandom(6 * 1024 * 1024)
    routes, _ = http
    routes["https://a.org/files/a_standardcharges.csv"] = lambda: response(
        200, body, {"Content-Type": "text/csv", "Content-Length": str(len(body) + 1000)})

    [result] = run(s3d.plan(ccns=["220001"]), s3)

    assert result.status == "failed" and "truncated download" in result.error
    assert objects(s3) == ["mrf/manifest.csv", "mrf/snapshot.json"]
    assert not s3.list_multipart_uploads(Bucket=BUCKET).get("Uploads")


def test_one_bad_site_does_not_stop_the_run(catalog, s3, http):
    routes, _ = http

    def boom():
        raise requests.ConnectionError("connection reset")

    routes["https://a.org/files/a_standardcharges.csv"] = boom
    routes["https://b.org/download?id=7"] = lambda: response(200, b'{"a": 1}', {"Content-Type": "application/json"})

    results = {r.item.ccn: r for r in run(s3d.plan(ccns=["220001", "220002"]), s3)}

    assert results["220001"].status == "failed" and "connection reset" in results["220001"].error
    assert results["220002"].status == "uploaded"


def test_a_later_success_replaces_the_earlier_failure_in_the_manifest(catalog, s3, http):
    routes, _ = http
    url = "https://a.org/files/a_standardcharges.csv"
    routes[url] = lambda: response(429)
    run(s3d.plan(ccns=["220001"]), s3)
    routes[url] = lambda: response(200, b"a,b\n", {"Content-Type": "text/csv"})

    run(s3d.plan(ccns=["220001"]), s3)

    body = s3.get_object(Bucket=BUCKET, Key="mrf/manifest.csv")["Body"].read().decode()
    rows = list(csv.DictReader(io.StringIO(body)))
    assert [(r["ccn"], r["status"]) for r in rows] == [("220001", "uploaded")]


def test_the_session_does_not_retry_429_or_wait_for_retry_after():
    retry = s3d.http_session().get_adapter("https://x.org").max_retries
    assert 429 not in retry.status_forcelist and 503 in retry.status_forcelist
    assert retry.respect_retry_after_header is False


# --------------------------------------------------------------------------- command line

def test_prune_option_errors_come_first_even_in_github_actions(catalog, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(SystemExit, match="cannot be combined"):
        cli.main(["s3-download", "--state", "MA", "--prune", "--limit", "3"])


def test_dry_run_lists_the_plan_without_aws_or_downloads(catalog, http, capsys):
    _, calls = http
    with patch.object(s3d, "s3_client", side_effect=AssertionError("no AWS in a dry run")):
        cli.main(["s3-download", "--state", "MA", "--dry-run"])

    out = capsys.readouterr().out
    assert "s3://hospital-price-transparency-uploads/mrf/MA/220001/a_standardcharges.csv.gz" in out
    assert "5 hospitals, 6 files (5 distinct links)" in out
    assert calls == []


def test_real_downloads_are_refused_in_github_actions(catalog, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(SystemExit, match="must be run locally"):
        cli.main(["s3-download", "--state", "MA"])
