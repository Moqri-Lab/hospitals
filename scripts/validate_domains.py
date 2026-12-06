import csv
import re
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]


def read_csv(path):
    with open(path, encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def validate_domains(domains, hospitals):
    errors = []
    warnings = []

    valid_ccns = {row["ccn"] for row in hospitals}
    counts = Counter(row["ccn"] for row in domains)

    for ccn, count in counts.items():
        if count > 1:
            errors.append(f"Duplicate CCN: {ccn}")

    for row in domains:
        ccn = row["ccn"]

        if not re.fullmatch(r"[0-9]{6}", ccn):
            errors.append(f"Invalid CCN: {ccn}")

        if not row["domains"].strip():
            errors.append(f"Missing domain: {ccn}")

        if ccn not in valid_ccns:
            warnings.append(f"CCN not in hospital registry: {ccn}")

        if not row["source"].strip():
            warnings.append(f"Missing source: {ccn}")

    return errors, warnings


def main():
    domains = read_csv(ROOT / "data/registry/domains.csv")
    hospitals = read_csv(ROOT / "data/registry/hospitals.csv")

    errors, warnings = validate_domains(domains, hospitals)

    print("Registry entries:", len(domains))
    print("Errors:", len(errors))
    print("Warnings:", len(warnings))

    for error in errors:
        print("ERROR:", error)

    for warning in warnings:
        print("WARNING:", warning)

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())