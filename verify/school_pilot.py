#!/usr/bin/env python
"""Summarize labeled, non-identifying end-to-end school pilot attempts.

This does not capture images, run recognition, certify PAD, or approve deployment.
See docs/school-records.md for the supervised pilot protocol.
"""

from __future__ import annotations

import argparse
import csv
import re
from collections import defaultdict
from pathlib import Path

FIELDS = ("lighting", "camera", "age_group", "attempt_type", "accepted")
ATTEMPT_TYPES = ("genuine", "impostor", "photo", "video")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}\Z")
MIN_GROUP_SIZE = 10


def read_attempts(path: Path) -> list[dict[str, str]]:
    """Reject extra columns so accidental names/IDs cannot enter a report."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or set(reader.fieldnames) != set(FIELDS):
            raise ValueError("CSV must contain exactly: " + ", ".join(FIELDS))
        attempts = []
        for number, row in enumerate(reader, start=2):
            if None in row or any(row.get(key) is None for key in FIELDS):
                raise ValueError(f"Row {number}: wrong number of fields")
            if any(not LABEL.fullmatch(row[key]) for key in FIELDS[:3]):
                raise ValueError(f"Row {number}: invalid condition label")
            if row["attempt_type"] not in ATTEMPT_TYPES:
                raise ValueError(f"Row {number}: invalid attempt type")
            if row["accepted"] not in ("0", "1"):
                raise ValueError(f"Row {number}: accepted must be 0 or 1")
            attempts.append(row)
            if len(attempts) > 100_000:
                raise ValueError("CSV exceeds 100000 attempts")
    if not attempts:
        raise ValueError("CSV contains no attempts")
    return attempts


def _result(rows: list[dict[str, str]], kind: str) -> tuple[int, int]:
    selected = [row for row in rows if row["attempt_type"] == kind]
    errors = sum(
        row["accepted"] == ("0" if kind == "genuine" else "1") for row in selected
    )
    return len(selected), errors


def summarize(rows: list[dict[str, str]]) -> str:
    lines = ["End-to-end school pilot (descriptive; not deployment approval)"]
    names = {
        "genuine": "false rejects",
        "impostor": "false matches",
        "photo": "photo spoofs accepted",
        "video": "video spoofs accepted",
    }
    for kind in ATTEMPT_TYPES:
        count, errors = _result(rows, kind)
        rate = f"{errors / count:.2%}" if count else "not measured"
        lines.append(f"{kind}: {count} attempts; {names[kind]}: {errors} ({rate})")
    for field in FIELDS[:3]:
        groups: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in rows:
            groups[row[field]].append(row)
        lines.append(f"{field} breakdown (cells below {MIN_GROUP_SIZE} suppressed):")
        suppressed = 0
        for label, group in sorted(groups.items()):
            for kind in ATTEMPT_TYPES:
                count, errors = _result(group, kind)
                if count < MIN_GROUP_SIZE:
                    suppressed += 1
                    continue
                lines.append(
                    f"  {label} / {kind}: n={count}, errors={errors} "
                    f"({errors / count:.2%})"
                )
        lines.append(f"  suppressed cells: {suppressed}")
    lines.append(
        "Small samples and zero observed errors do not prove a low error rate "
        "or spoof resistance. Review all failures and the manual route."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=Path, help="local, non-identifying pilot CSV")
    args = parser.parse_args(argv)
    try:
        rows = read_attempts(args.csv_file)
    except (OSError, UnicodeError, ValueError) as error:
        parser.exit(2, f"Pilot input error: {error}\n")
    print(summarize(rows))
    missing = set(ATTEMPT_TYPES) - {row["attempt_type"] for row in rows}
    if missing:
        print("Incomplete pilot: missing " + ", ".join(sorted(missing)))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
