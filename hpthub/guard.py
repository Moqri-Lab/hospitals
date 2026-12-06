"""Keep a failed or partial download from replacing a committed data file with a much smaller one."""

import csv
import os
from pathlib import Path

MIN_SHARE = 0.8  # a new file must keep at least this share of the rows the old one had


def count_rows(path: Path) -> int:
    """Data rows in a CSV file (the header is not counted)."""
    if not path.exists():
        return 0
    with path.open(newline="", encoding="utf-8") as f:
        return max(0, sum(1 for _ in csv.reader(f)) - 1)


def check_not_smaller(path: Path, new_rows: int, min_share: float = MIN_SHARE) -> None:
    """Stop the script, before it writes, when the new result is far smaller than the file on disk."""
    old_rows = count_rows(path)
    if old_rows and new_rows < old_rows * min_share and os.environ.get("HPTHUB_ALLOW_SHRINK") != "1":
        raise SystemExit(f"{path.name}: this run found {new_rows} rows but the committed file has {old_rows}. "
                         "Not overwriting it (a failed or partial download?). "
                         "Set HPTHUB_ALLOW_SHRINK=1 if the smaller result is correct.")
