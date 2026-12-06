"""Parse the CMS `cms-hpt.txt` discovery file.

Since 2025 every hospital must publish a plain-text file at the root of its
public website (``https://<domain>/cms-hpt.txt``) that lists one block per
hospital location::

    location-name: West Mercy Hospital
    source-page-url: https://westmercy.org/price-transparency
    mrf-url: https://westmercy.org/files/12-3456789_west-mercy_standardcharges.csv
    contact-name: Jane Doe
    contact-email: jane.doe@westmercy.org

Blocks are separated by blank lines. Real-world files are messy, so the parser
is lenient: keys are case-insensitive, separators may be ``:`` or ``=``,
blocks may be split by a repeated ``location-name`` instead of a blank line,
and BOMs / CRLF / stray HTML are tolerated or flagged.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, asdict
from urllib.parse import urlsplit

KNOWN_KEYS = ("location-name", "source-page-url", "mrf-url", "contact-name", "contact-email")
REQUIRED_KEYS = ("location-name", "source-page-url", "mrf-url", "contact-name", "contact-email")

_KEY_ALIASES = {
    "location_name": "location-name",
    "locationname": "location-name",
    "location": "location-name",
    "source_page_url": "source-page-url",
    "sourcepageurl": "source-page-url",
    "source-page": "source-page-url",
    "mrf_url": "mrf-url",
    "mrfurl": "mrf-url",
    "mrf": "mrf-url",
    "contact_name": "contact-name",
    "contactname": "contact-name",
    "contact_email": "contact-email",
    "contactemail": "contact-email",
}

_LINE_RE = re.compile(r"^\s*([A-Za-z_\- ]{2,40}?)\s*[:=]\s*(.*?)\s*$")


_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# a host (two or more labels, ASCII or punycode) with an optional port and an optional path, query or fragment
_SCHEMELESS = re.compile(
    rf"(?:{_LABEL}\.)+(?P<tld>[a-z]{{2,24}}|xn--[a-z0-9-]{{1,59}})(?::(?P<port>\d{{1,5}}))?(?P<rest>[/?#]\S*)?",
    re.I | re.A,
)
_MISTYPED_SCHEME = re.compile(r"(https?):/{0,2}(?=\w)(.*)", re.I | re.S | re.A)
# a bare "readme.md" or "prices.csv" is a file name, not a website
_FILE_EXTENSIONS = frozenset({
    "csv", "json", "zip", "xlsx", "xlsm", "xls", "xml", "txt", "gz", "pdf", "doc", "docx", "htm", "html", "md",
    "aspx", "ashx", "asp", "jsp", "cfm", "php",
})


def _is_host_and_path(value: str) -> bool:
    m = _SCHEMELESS.fullmatch(value)
    if not m:
        return False
    if m.group("port") and not 1 <= int(m.group("port")) <= 65535:
        return False
    rest = m.group("rest") or ""
    return rest.startswith("/") or m.group("tld").lower() not in _FILE_EXTENSIONS


def _has_host(url: str) -> bool:
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:  # e.g. an unbalanced [ in the host
        return False


def _web_url(value: str, key: str, issues: list[str]) -> str:
    """Return a link the website can safely render, or "".

    Only http(s) links come out. A host with a path (``www.a.org/prices``) gets ``https://``,
    ``https:www.a.org`` is repaired, and everything else (``javascript:``, ``data:``, relative paths,
    control characters, a bare ``https://``) is dropped, because the site renders these as links."""
    if not value:
        return value
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in value):  # control and invisible formatting characters
        issues.append(f"{key} contains control characters; dropped {value[:80]!r}")
        return ""
    scheme, sep, _ = value.partition("://")
    if sep and scheme.lower() in ("http", "https"):
        if _has_host(value):
            return value
        issues.append(f"{key} has no host; dropped {value[:80]!r}")
        return ""
    mistyped = _MISTYPED_SCHEME.fullmatch(value)
    if mistyped and _is_host_and_path(mistyped.group(2)):
        issues.append(f"{key} had a malformed scheme; repaired")
        return f"{mistyped.group(1).lower()}://{mistyped.group(2)}"
    if _is_host_and_path(value):
        issues.append(f"{key} had no scheme; https:// assumed")
        return "https://" + value
    issues.append(f"{key} is not an http(s) link; dropped {value[:80]!r}")
    return ""


@dataclass
class HptEntry:
    location_name: str = ""
    source_page_url: str = ""
    mrf_url: str = ""
    contact_name: str = ""
    contact_email: str = ""
    issues: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["issues"] = "; ".join(self.issues)
        return d


@dataclass
class HptFile:
    entries: list[HptEntry]
    issues: list[str]

    @property
    def ok(self) -> bool:
        return bool(self.entries) and not any(i.startswith("fatal") for i in self.issues)


def _norm_key(raw: str) -> str | None:
    k = raw.strip().lower().replace(" ", "-")
    if k in KNOWN_KEYS:
        return k
    return _KEY_ALIASES.get(k) or _KEY_ALIASES.get(k.replace("-", "_"))


def parse(text: str) -> HptFile:
    issues: list[str] = []
    text = text.replace("\x00", "")
    text = re.sub("[\u200b\u200c\u200d\u2060\ufeff]", "", text).replace("\u00a0", " ")
    text = re.sub("[\u2010-\u2015]", "-", text)
    head = text[:2000].lower()
    if "<html" in head or "<!doctype" in head:
        return HptFile([], ["fatal: response is HTML, not a cms-hpt.txt file"])

    entries: list[HptEntry] = []
    cur: dict[str, str] = {}

    def flush():
        if cur:
            e = HptEntry(
                location_name=cur.get("location-name", ""),
                source_page_url=cur.get("source-page-url", ""),
                mrf_url=cur.get("mrf-url", ""),
                contact_name=cur.get("contact-name", ""),
                contact_email=cur.get("contact-email", ""),
            )
            for k in REQUIRED_KEYS:
                if not cur.get(k):
                    e.issues.append(f"missing {k}")
            e.source_page_url = _web_url(e.source_page_url, "source-page-url", e.issues)
            e.mrf_url = _web_url(e.mrf_url, "mrf-url", e.issues)
            entries.append(e)
        cur.clear()

    unknown = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            if not line:
                flush()
            continue
        m = _LINE_RE.match(line)
        if not m:
            continue
        key = _norm_key(m.group(1))
        if key is None:
            unknown.add(m.group(1).strip().lower())
            continue
        # a repeated key without a blank line starts a new block
        if key in cur:
            flush()
        cur[key] = m.group(2)
    flush()

    if unknown:
        issues.append("unknown keys: " + ", ".join(sorted(unknown))[:200])
    if not entries:
        issues.append("fatal: no location blocks found")
    return HptFile(entries, issues)
