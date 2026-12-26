"""Download hospital price files (MRFs) from their catalog links straight into S3 (#134).

Each file is streamed from the hospital's server, gzipped on the way and uploaded with a
multipart upload, so nothing has to fit on local disk. Objects go to

    s3://<bucket>/<prefix>/<state>/<ccn>/<file name>.gz

and every attempt is recorded in s3://<bucket>/<prefix>/manifest.csv, one row per object
(the latest attempt wins). A file that is already in S3 is skipped, so a run can restart.
When several hospitals list the same link, the file is downloaded once and copied inside S3.

Blocks (HTTP 403, 429, Cloudflare or other bot checks, HTML pages) are recorded in the
manifest as they are. The downloader does not try to get around them.

Credentials come from the standard AWS environment variables or a named profile
(--profile). Never put keys in the repository.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import subprocess
import hashlib
import io
import re
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .http import session

ROOT = Path(__file__).resolve().parent.parent
MRF_FILE = ROOT / "data" / "discovery" / "hospital_mrfs.csv"
HOSPITALS_FILE = ROOT / "data" / "registry" / "hospitals.csv"
CATALOG_FILE = ROOT / "data" / "catalog.csv"
SITE_FILE = ROOT / "data.json"

BUCKET = "hospital-price-transparency-uploads"
PREFIX = "mrf"
REGION = "us-east-1"

CHUNK_SIZE = 1024 * 1024          # bytes read from the hospital's server at a time
PART_SIZE = 64 * 1024 * 1024      # S3 multipart part size: 64 MiB x 10,000 parts = 640 GiB max
MANIFEST_EVERY = 10               # save the manifest to S3 after this many finished files
DATAVERSE_FILE_LIMIT = 2_500_000_000   # Harvard Dataverse per-file upload limit (#135)

MANIFEST_FIELDS = [
    "ccn", "state", "mrf_url", "s3_key", "status", "bytes", "gz_bytes", "sha256",
    "http_status", "content_type", "seconds", "error", "finished_at",
    "match_status", "match_score", "txt_check", "catalog_commit",
]
BOT_CHECK_HOSTS = ("validate.perfdrive.com", "captcha-delivery.com", "hcaptcha.com")
# Email-security wrappers around a link, which can carry the address of whoever got the email
# (#101, #126). Such links are left out of the snapshot until the crawler unwraps them.
WRAPPER_HOSTS = ("safelinks.protection.outlook.com", "urldefense.com", "urldefense.proofpoint.com",
                 "linkprotect.cudasvc.com")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


@dataclass
class Item:
    ccn: str
    state: str
    url: str
    fmt: str
    key: str
    catalog_bytes: int = 0
    match_status: str = ""
    match_score: str = ""
    txt_check: str = ""


@dataclass
class Result:
    item: Item
    status: str = ""                     # uploaded, copied, skipped, failed
    bytes: int = 0
    gz_bytes: int = 0
    sha256: str = ""
    http_status: str = ""
    content_type: str = ""
    seconds: float = 0.0
    error: str = ""
    catalog_commit: str = ""

    def row(self) -> dict:
        return {
            "ccn": self.item.ccn, "state": self.item.state, "mrf_url": self.item.url,
            "s3_key": self.item.key if self.status in ("uploaded", "copied", "skipped") else "",
            "status": self.status, "bytes": self.bytes or "", "gz_bytes": self.gz_bytes or "",
            "sha256": self.sha256, "http_status": self.http_status,
            "content_type": self.content_type, "seconds": round(self.seconds, 3),
            "error": self.error,
            "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "match_status": self.item.match_status, "match_score": self.item.match_score,
            "txt_check": self.item.txt_check, "catalog_commit": self.catalog_commit,
        }


class BlockedError(Exception):
    """The server refused us or sent something that is not a price file."""


def http_session():
    """The project's session (same User-Agent), but retrying only temporary server errors.

    A 429 or 403 is recorded straight away instead of being retried: the server has told us
    to stop, and the shared session would otherwise honour any Retry-After, even an hour long.
    """
    s = session()
    retry = Retry(total=2, backoff_factor=2, status_forcelist=(500, 502, 503, 504),
                  allowed_methods=("GET",), respect_retry_after_header=False, raise_on_status=False)
    adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8)
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    return s


# ----------------------------------------------------------------------------- planning

def _states() -> dict[str, str]:
    with HOSPITALS_FILE.open(encoding="utf-8-sig", newline="") as f:
        return {r["ccn"]: (r.get("state") or "").strip().upper() for r in csv.DictReader(f)}


def _txt_checks() -> dict[tuple[str, str], str]:
    if not CATALOG_FILE.exists():
        return {}
    with CATALOG_FILE.open(encoding="utf-8-sig", newline="") as f:
        return {(r["ccn"], r["mrf_url"].strip()): r.get("txt_check", "") for r in csv.DictReader(f)}


def unsafe_link(url: str) -> str:
    """Why a link must not go into the snapshot, or "" if it is fine."""
    host = (urlsplit(url).hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in WRAPPER_HOSTS):
        return f"email-security wrapper link ({host}), see #101"
    if EMAIL.search(unquote(url)):
        return "link contains an email address, see #101"
    return ""


def _safe_name(name: str) -> str:
    name = unquote(name).strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return re.sub(r"_+", "_", name)[:150]


def file_name(url: str, fmt: str, ccn: str, hint: str = "") -> str:
    """A readable, S3-safe name for the file, from the server's file name or the URL."""
    url_id = hashlib.sha256(url.encode()).hexdigest()[:16]
    name = _safe_name(hint) or _safe_name(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    ext = fmt if fmt in {"csv", "json", "zip", "xlsx", "xls", "txt"} else ""
    if not name:
        name = f"{ccn}_{url_id}"
    if ext and not name.lower().endswith("." + ext):
        name = f"{name}.{ext}"
    return name


def plan(*, states=None, ccns=None, limit=None, prefix=PREFIX, exclude_ccns=None,
         skipped=None) -> list[Item]:
    """Every matched price-file link, as S3 keys, filtered by state and CCN.

    Links for exclude_ccns (e.g. known wrong matches, #137) and links that could carry an
    email address (#101) are left out; the latter are appended to `skipped` as (ccn, reason).
    """
    states = {s.strip().upper() for s in states or [] if s.strip()}
    ccns = {c.strip() for c in ccns or [] if c.strip()}
    exclude = {c.strip() for c in exclude_ccns or [] if c.strip()}
    state_of = _states()
    txt_check = _txt_checks()
    items: list[Item] = []
    seen: set[tuple[str, str]] = set()
    names: dict[str, set[str]] = {}

    with MRF_FILE.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            ccn, url = row["ccn"].strip(), row["mrf_url"].strip()
            if not url or not row["match_status"].startswith("matched") or (ccn, url) in seen:
                continue
            state = state_of.get(ccn, "") or "XX"
            if states and state not in states or ccns and ccn not in ccns or ccn in exclude:
                continue
            seen.add((ccn, url))
            reason = unsafe_link(url)
            if reason:
                if skipped is not None:
                    skipped.append((ccn, reason))
                continue
            fmt = row.get("mrf_format", "").strip().lower()
            name = file_name(url, fmt, ccn, row.get("mrf_filename", ""))
            used = names.setdefault(ccn, set())
            if name.lower() in used:     # two links with the same file name for one hospital
                stem, dot, ext = name.rpartition(".")
                tag = hashlib.sha256(url.encode()).hexdigest()[:8]
                name = f"{stem}_{tag}.{ext}" if dot else f"{name}_{tag}"
            used.add(name.lower())
            size = row.get("mrf_bytes", "").strip()
            items.append(Item(ccn, state, url, fmt, f"{prefix}/{state}/{ccn}/{name}.gz",
                              int(float(size)) if size else 0, row["match_status"],
                              row.get("match_score", ""), txt_check.get((ccn, url), "")))

    items.sort(key=lambda i: (i.state, i.ccn, i.key))
    return items[:limit] if limit else items


# ----------------------------------------------------------------------------- manifest

class Manifest:
    """manifest.csv in S3: one row per object or failed link, the latest attempt wins."""

    def __init__(self, s3, bucket: str, key: str):
        self.s3, self.bucket, self.key = s3, bucket, key
        self.rows: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.pending = 0

    @staticmethod
    def _id(row: dict) -> str:
        return row["s3_key"] or f"{row['ccn']}|{row['mrf_url']}"

    def load(self) -> "Manifest":
        try:
            body = self.s3.get_object(Bucket=self.bucket, Key=self.key)["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return self
        for row in csv.DictReader(io.StringIO(body.decode("utf-8"))):
            self.rows[self._id(row)] = {k: row.get(k, "") for k in MANIFEST_FIELDS}
        return self

    def add(self, row: dict) -> None:
        with self.lock:
            if row["status"] != "failed":           # a success replaces an earlier failure
                self.rows.pop(f"{row['ccn']}|{row['mrf_url']}", None)
            self.rows[self._id(row)] = row
            self.pending += 1
            if self.pending >= MANIFEST_EVERY:
                self._save()

    def uploaded_key_for(self, url: str) -> str:
        with self.lock:
            for row in self.rows.values():
                if row["mrf_url"] == url and row["status"] in ("uploaded", "copied") and row["s3_key"]:
                    return row["s3_key"]
        return ""

    def remove(self, row_id: str) -> None:
        with self.lock:
            self.rows.pop(row_id, None)
            self.pending += 1

    def row_for_key(self, key: str) -> dict:
        with self.lock:
            return dict(self.rows.get(key, {}))

    def save(self) -> None:
        with self.lock:
            self._save()

    def _save(self) -> None:
        out = io.StringIO()
        w = csv.DictWriter(out, fieldnames=MANIFEST_FIELDS, lineterminator="\n")
        w.writeheader()
        for row in sorted(self.rows.values(), key=lambda r: (r["state"], r["ccn"], r["mrf_url"])):
            w.writerow(row)
        self.s3.put_object(Bucket=self.bucket, Key=self.key, Body=out.getvalue().encode("utf-8"),
                           ContentType="text/csv")
        self.pending = 0


# ----------------------------------------------------------------------------- transfer

def _exists(s3, bucket: str, key: str) -> dict | None:
    try:
        return s3.head_object(Bucket=bucket, Key=key)
    except s3.exceptions.ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise


def _check_response(resp) -> None:
    """Raise BlockedError for a refusal or a page that is not a price file."""
    status = resp.status_code
    host = urlsplit(resp.url or "").hostname or ""
    h = resp.headers
    if any(host == b or host.endswith("." + b) for b in BOT_CHECK_HOSTS):
        raise BlockedError(f"redirected to a bot-check page ({host})")
    if h.get("cf-mitigated", "").lower() == "challenge":
        raise BlockedError(f"blocked by a Cloudflare challenge (HTTP {status})")
    if status == 429:
        raise BlockedError("rate-limited (HTTP 429)")
    if status in (401, 403):
        cf = "cloudflare" in h.get("Server", "").lower()
        raise BlockedError(f"refused automated access (HTTP {status}{', Cloudflare' if cf else ''})")
    if status >= 400:
        raise BlockedError(f"HTTP {status}")
    if "html" in h.get("Content-Type", "").lower():
        raise BlockedError("returned a web page (HTML) instead of a price file")


def _looks_like_html(first: bytes) -> bool:
    head = first[:512].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


def _metadata(item: Item, sha256: str = "", size: int = 0) -> dict:
    meta = {"ccn": item.ccn, "source-url": quote(item.url, safe=":/?&=%#@+,;~")[:1800]}
    if sha256:
        meta.update({"sha256": sha256, "original-bytes": str(size)})
    return meta


def stream_to_s3(s3, bucket: str, item: Item, http, result: Result) -> None:
    """Download item.url, gzip it on the fly and upload it to item.key.

    Small files go up in one PUT. Larger ones use a multipart upload, which only becomes a
    visible object when it is completed, so a crash never leaves a half file in S3. The
    original size and SHA-256 always go in the manifest; small files also carry them as
    object metadata (a multipart upload sets metadata before the checksum is known).
    """
    compressor = zlib.compressobj(6, zlib.DEFLATED, 31)      # wbits 31 = gzip container
    sha = hashlib.sha256()
    buf = bytearray()
    parts: list[dict] = []
    upload_id = None
    size = gz_size = 0

    def send_part(n: int) -> None:
        nonlocal upload_id
        if upload_id is None:
            upload_id = s3.create_multipart_upload(
                Bucket=bucket, Key=item.key, ContentType="application/gzip",
                Metadata=_metadata(item))["UploadId"]
        body = bytes(buf[:n])
        del buf[:n]
        r = s3.upload_part(Bucket=bucket, Key=item.key, UploadId=upload_id,
                           PartNumber=len(parts) + 1, Body=body)
        parts.append({"PartNumber": len(parts) + 1, "ETag": r["ETag"]})

    try:
        with http.get(item.url, stream=True, timeout=(15, 120),
                      headers={"Accept-Encoding": "identity"}) as resp:
            result.http_status = str(resp.status_code)
            result.content_type = resp.headers.get("Content-Type", "")[:80]
            _check_response(resp)
            expected = resp.headers.get("Content-Length")
            encoded = resp.headers.get("Content-Encoding", "identity").lower() not in ("", "identity")
            first = True
            for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):   # decodes gzip/deflate transfers
                if not chunk:
                    continue
                if first:
                    first = False
                    if _looks_like_html(chunk):
                        raise BlockedError("returned a web page (HTML) instead of a price file")
                size += len(chunk)
                sha.update(chunk)
                out = compressor.compress(chunk)
                gz_size += len(out)
                buf += out
                while len(buf) >= PART_SIZE:
                    send_part(PART_SIZE)
            if size == 0:
                raise ValueError("empty response")
            if expected and not encoded and size != int(expected):
                raise ValueError(f"truncated download: got {size:,} of {int(expected):,} bytes")
        tail = compressor.flush()
        gz_size += len(tail)
        buf += tail
        if upload_id is None:
            s3.put_object(Bucket=bucket, Key=item.key, Body=bytes(buf), ContentType="application/gzip",
                          Metadata=_metadata(item, sha.hexdigest(), size))
        else:
            send_part(len(buf))
            s3.complete_multipart_upload(Bucket=bucket, Key=item.key, UploadId=upload_id,
                                         MultipartUpload={"Parts": parts})
            upload_id = None
    except BaseException:
        if upload_id is not None:      # never leave half an upload behind (unfinished parts still cost money)
            try:
                s3.abort_multipart_upload(Bucket=bucket, Key=item.key, UploadId=upload_id)
            except Exception:
                pass
        raise
    result.status, result.bytes, result.gz_bytes = "uploaded", size, gz_size
    result.sha256 = sha.hexdigest()


def process(s3, bucket: str, item: Item, manifest: Manifest, http_factory=None,
            catalog_commit: str = "") -> Result:
    result = Result(item, catalog_commit=catalog_commit)
    start = time.perf_counter()
    try:
        head = _exists(s3, bucket, item.key)
        if head is not None:
            meta = head.get("Metadata", {})
            prev = manifest.row_for_key(item.key)
            result.status, result.gz_bytes = "skipped", head.get("ContentLength", 0)
            result.sha256 = meta.get("sha256") or prev.get("sha256", "")
            raw = meta.get("original-bytes") or prev.get("bytes", "")
            result.bytes = int(raw) if str(raw).isdigit() else 0
            result.http_status = prev.get("http_status", "")
            result.content_type = prev.get("content_type", "")
            result.catalog_commit = prev.get("catalog_commit") or catalog_commit
            return result
        source = manifest.uploaded_key_for(item.url)
        if source and source != item.key and _exists(s3, bucket, source) is not None:
            s3.copy({"Bucket": bucket, "Key": source}, bucket, item.key)   # managed copy, any size
            prev = manifest.row_for_key(source)
            result.status = "copied"
            result.bytes = int(prev.get("bytes") or 0)
            result.gz_bytes = int(prev.get("gz_bytes") or 0)
            result.sha256, result.http_status = prev.get("sha256", ""), prev.get("http_status", "")
            result.content_type = prev.get("content_type", "")
            return result
        with (http_factory or http_session)() as http:
            stream_to_s3(s3, bucket, item, http, result)
    except BlockedError as e:
        result.status, result.error = "failed", str(e)
    except Exception as e:  # one bad site must not stop the run (#103)
        result.status, result.error = "failed", f"{type(e).__name__}: {e}"[:300]
        resp = getattr(e, "response", None)
        if resp is not None and getattr(resp, "status_code", None):
            result.http_status = str(resp.status_code)
    finally:
        result.seconds = time.perf_counter() - start
        if result.status:
            manifest.add(result.row())
    return result


# ----------------------------------------------------------------------------- run

def s3_client(profile: str | None = None, region: str = REGION):
    import boto3                                  # optional dependency: pip install -e '.[s3]'
    return boto3.Session(profile_name=profile, region_name=region).client("s3")


def catalog_info() -> dict:
    """Which catalog the plan came from: the last commit that changed the price-file links."""
    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True,
                                  timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    rel = str(MRF_FILE.relative_to(ROOT)) if MRF_FILE.is_relative_to(ROOT) else str(MRF_FILE)
    info = {"catalog_commit": git("log", "-1", "--format=%H", "--", rel),
            "catalog_has_local_changes": bool(git("status", "--porcelain", "--", rel)),
            "catalog_built_at": ""}
    try:
        info["catalog_built_at"] = json.loads(SITE_FILE.read_text())["generated_at"]
    except (OSError, ValueError, KeyError):
        pass
    return info


def prune(items: list[Item], *, s3, bucket: str = BUCKET, prefix: str = PREFIX, states=None,
          dry_run: bool = False, log=print) -> list[str]:
    """Make S3 match the plan: delete objects and manifest rows the plan no longer has.

    Only looks under the given states (all states when none are given), so files of other
    states are never touched. Use it after excluding wrong matches (#137) or a catalog fix.
    """
    manifest = Manifest(s3, bucket, f"{prefix}/manifest.csv").load()
    keep_keys = {it.key for it in items}
    keep_links = {(it.ccn, it.url) for it in items}
    scope = sorted({s.strip().upper() for s in states or [] if s.strip()})
    prefixes = [f"{prefix}/{st}/" for st in scope] or [f"{prefix}/"]
    removed: list[str] = []

    for pre in prefixes:
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=pre):
            for obj in page.get("Contents", []):
                key = obj["Key"]
                if key.count("/") < 3 or key in keep_keys:       # manifest.csv, snapshot.json, kept files
                    continue
                removed.append(key)
                log(f"{'would delete' if dry_run else 'deleted':12} s3://{bucket}/{key}")
                if not dry_run:
                    s3.delete_object(Bucket=bucket, Key=key)

    for row_id, row in list(manifest.rows.items()):
        if scope and row["state"] not in scope:
            continue
        if row["s3_key"] in keep_keys or (not row["s3_key"] and (row["ccn"], row["mrf_url"]) in keep_links):
            continue
        if row_id not in removed:
            log(f"{'would drop' if dry_run else 'dropped':12} manifest row {row['ccn']} {row['s3_key'] or row['mrf_url']}")
        if not dry_run:
            manifest.remove(row_id)
    if not dry_run:
        manifest.save()
    return removed


def write_snapshot(s3, bucket: str, prefix: str, run_info: dict) -> None:
    """Record each run, and the catalog it used, in <prefix>/snapshot.json."""
    key = f"{prefix}/snapshot.json"
    try:
        doc = json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        doc = {"runs": []}
    doc.setdefault("runs", []).append(run_info)
    doc["latest"] = run_info
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(doc, indent=2).encode("utf-8"),
                  ContentType="application/json")


def run(items: list[Item], *, s3, bucket: str = BUCKET, prefix: str = PREFIX, workers: int = 4,
        http_factory=None, log=print, catalog: dict | None = None, selection: dict | None = None
        ) -> list[Result]:
    catalog = catalog_info() if catalog is None else catalog
    commit = catalog.get("catalog_commit", "")
    started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    manifest = Manifest(s3, bucket, f"{prefix}/manifest.csv").load()
    results: list[Result] = []

    # Download each link once: the first hospital listing a link fetches it, the others copy it.
    first: dict[str, Item] = {}
    later: list[Item] = []
    for it in items:
        if it.url in first:
            later.append(it)
        else:
            first[it.url] = it

    def report(r: Result) -> None:
        mb = f"{r.bytes / 1e6:,.1f} MB -> {r.gz_bytes / 1e6:,.1f} MB gz" if r.bytes else ""
        log(f"{r.status:8} {r.item.ccn} {r.item.key} {mb} {r.error}".rstrip())

    try:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = [pool.submit(process, s3, bucket, it, manifest, http_factory, commit)
                       for it in first.values()]
            for f in as_completed(futures):
                results.append(f.result())
                report(results[-1])
        for it in later:
            results.append(process(s3, bucket, it, manifest, http_factory, commit))
            report(results[-1])
    finally:
        manifest.save()
        counts: dict[str, int] = {}
        for r in results:
            counts[r.status] = counts.get(r.status, 0) + 1
        write_snapshot(s3, bucket, prefix, {
            **catalog, "selection": selection or {}, "started_at": started,
            "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "files": len(results), "counts": counts})
    return results


def summary(results: list[Result], skipped: list | None = None) -> str:
    by = {}
    for r in results:
        by[r.status] = by.get(r.status, 0) + 1
    done = [r for r in results if r.status in ("uploaded", "copied", "skipped")]
    raw = sum(r.bytes for r in done) / 1e9
    gz = sum(r.gz_bytes for r in done) / 1e9
    secs = sum(r.seconds for r in results if r.status == "uploaded")
    got = sum(r.bytes for r in results if r.status == "uploaded") / 1e6
    speed = f", {got / secs:,.1f} MB/s per download" if secs else ""
    parts = ", ".join(f"{n} {s}" for s, n in sorted(by.items()))
    lines = [f"{len(results)} files: {parts}. In S3: {raw:,.2f} GB original, {gz:,.2f} GB gzipped{speed}."]
    big = [r for r in done if r.gz_bytes > DATAVERSE_FILE_LIMIT]
    for r in big:
        lines.append(f"OVER 2.5 GB after gzip (too big for one Dataverse upload, #135): "
                     f"{r.item.ccn} {r.item.key} ({r.gz_bytes / 1e9:,.2f} GB)")
    if skipped:
        lines.append(f"Left out {len(skipped)} link(s) that could carry an email address (#101): "
                     + ", ".join(sorted({c for c, _ in skipped})))
    return "\n".join(lines)
