"""Parse the CMS `cms-hpt.txt` discovery file.

Since 2025 every hospital must publish a plain-text file at the root of its
public website (``https://<domain>/cms-hpt.txt``) that lists one block per
hospital location::

    location-name: West Mercy Hospital
    source-page-url: https://westmercy.org/price-transparency
    mrf-url: https://westmercy.org/files/12-3456789_west-mercy_standardcharges.csv
    contact-name: Jane Doe
    contact-email: jane.doe@westmercy.org

Blocks are separated by blank lines. A repeated key also starts the next block. A file
that puts a blank line after most fields is read by key order instead (a field that
comes earlier than the previous one starts a new block), and a line that holds three or
more fields in the CMS order is split. Real-world files are messy, so the parser
is lenient: keys are case-insensitive, separators may be ``:`` or ``=``, and
BOMs / CRLF / stray HTML are tolerated or flagged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict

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


_INLINE_KEY = re.compile(
    r"(?<!\S)(location[-_ ]?name|source[-_ ]?page[-_ ]?url|mrf[-_ ]?url|contact[-_ ]?name|contact[-_ ]?email)\s*:",
    re.I,
)


# A line is split into fields only when it holds at least this many keys, in the CMS order, so a value that
# happens to contain text like "contact email:" stays whole.
_INLINE_MIN_KEYS = 3
# A file is "double spaced" when at least this share of its field lines is followed by a blank line.
# Normally spaced files stay under one half, because only the last field of an entry is followed by one.
_DOUBLE_SPACED_SHARE = 0.6


def _value(raw: str, more_follows: bool) -> str:
    value = raw.strip()
    return value.rstrip(";,|").rstrip() if more_follows else value


def _fields(line: str) -> list[tuple[str, str]]:
    """The (key, value) pairs on one line: normally one, but some files put every field on one line."""
    hits = list(_INLINE_KEY.finditer(line))
    order = [KNOWN_KEYS.index(_norm_key(h.group(1))) for h in hits]
    # a one-line entry lists its keys in the CMS order, so key-like words inside a value do not qualify
    if len(hits) >= _INLINE_MIN_KEYS and order == sorted(set(order)) and hits[0].start() == 0:
        ends = [h.start() for h in hits[1:]] + [len(line)]
        # a ; , or | between two fields is a separator, not part of the value
        return [(h.group(1), _value(line[h.end():end], end < len(line))) for h, end in zip(hits, ends)]
    m = _LINE_RE.match(line)
    return [(m.group(1), m.group(2))] if m else []


def _norm_key(raw: str) -> str | None:
    k = raw.strip().lower().replace(" ", "-")
    if k in KNOWN_KEYS:
        return k
    return _KEY_ALIASES.get(k) or _KEY_ALIASES.get(k.replace("-", "_"))


def _is_double_spaced(lines: list[str]) -> bool:
    """True when nearly every field is followed by a blank line (blank lines then say nothing about entries)."""
    field_lines = [i for i, line in enumerate(lines) if line and not line.startswith("#") and _fields(line)]
    if len(field_lines) < 2:
        return False
    blank_after = sum(1 for i in field_lines[:-1] if i + 1 < len(lines) and not lines[i + 1])
    return blank_after / (len(field_lines) - 1) >= _DOUBLE_SPACED_SHARE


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
            if e.mrf_url and not e.mrf_url.lower().startswith(("http://", "https://")):
                e.issues.append("mrf-url is not an absolute http(s) URL")
            entries.append(e)
        cur.clear()

    unknown = set()
    lines = [raw_line.strip() for raw_line in text.splitlines()]
    double_spaced = _is_double_spaced(lines)
    last, after_blank = -1, False  # position of the last key read in the CMS field order, and whether a blank line followed it
    for line in lines:
        if not line or line.startswith("#"):
            if not line:
                if double_spaced:
                    after_blank = True
                else:
                    flush()
            continue
        for raw_key, value in _fields(line):
            key = _norm_key(raw_key)
            if key is None:
                unknown.add(raw_key.strip().lower())
                continue
            order = KNOWN_KEYS.index(key)
            # a repeated key starts the next block; so does a key that comes earlier in the CMS field
            # order than the last one when a blank line came between them (an entry that lacks fields)
            if key in cur or (after_blank and order < last):
                flush()
            cur[key] = value
            last, after_blank = order, False
    flush()

    if unknown:
        issues.append("unknown keys: " + ", ".join(sorted(unknown))[:200])
    if not entries:
        issues.append("fatal: no location blocks found")
    return HptFile(entries, issues)
