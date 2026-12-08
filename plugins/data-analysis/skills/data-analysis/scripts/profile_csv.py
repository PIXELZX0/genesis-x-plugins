#!/usr/bin/env python3
"""Profile a CSV file with the standard library: types, missing values, ranges, top values."""
import argparse
import collections
import csv
import sys
from datetime import datetime

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S")
MISSING = {"", "na", "n/a", "null", "none", "nan", "-"}


def number(v):
    s = v.strip().replace(",", "").lstrip("$€£₩")
    if s.endswith("%"):
        s = s[:-1]
    try:
        return float(s)
    except ValueError:
        return None


def date(v):
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(v.strip(), f)
        except ValueError:
            pass
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("path")
    ap.add_argument("--delimiter", default=None, help="field separator (sniffed when omitted)")
    ap.add_argument("--top", type=int, default=5, help="most common values to show")
    a = ap.parse_args()

    with open(a.path, newline="", encoding="utf-8-sig", errors="replace") as fh:
        sample = fh.read(65536)
        fh.seek(0)
        delim = a.delimiter
        if delim is None:
            try:
                delim = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delim = ","
        rows = list(csv.reader(fh, delimiter=delim))
    if not rows:
        sys.exit("empty file")
    header, data = rows[0], rows[1:]
    print(f"{a.path}: {len(data)} rows x {len(header)} columns (delimiter {delim!r})")
    widths = collections.Counter(len(r) for r in data)
    if len(widths) > 1:
        print(f"warning: rows have different field counts: {dict(widths)}")
    dupes = len(data) - len({tuple(r) for r in data})
    if dupes:
        print(f"warning: {dupes} duplicate rows")
    print()
    for i, name in enumerate(header):
        values = [r[i] if i < len(r) else "" for r in data]
        present = [v for v in values if v.strip().lower() not in MISSING]
        missing = len(values) - len(present)
        nums = [n for n in (number(v) for v in present) if n is not None]
        dates = [d for d in (date(v) for v in present[:2000]) if d is not None]
        distinct = len(set(present))
        if present and len(nums) == len(present):
            kind = "number"
            detail = f"min {min(nums):g}  max {max(nums):g}  mean {sum(nums) / len(nums):.4g}"
        elif present and len(dates) == min(len(present), 2000):
            kind = "date"
            detail = f"from {min(dates):%Y-%m-%d}  to {max(dates):%Y-%m-%d}"
        else:
            kind = "text" if not nums else f"mixed ({len(nums)} numeric)"
            top = collections.Counter(present).most_common(a.top)
            detail = "top: " + ", ".join(f"{v[:30]!r} x{c}" for v, c in top)
        print(f"- {name or f'(column {i + 1})'}: {kind}, {missing} missing, {distinct} distinct")
        print(f"    {detail}")


if __name__ == "__main__":
    main()
