"""Command line: python3 -m vatsum <dir> [--by-month]"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .summary import read_directory, summarize, write_csv


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vatsum",
        description="VAT summary, as CSV, of a directory of NAV Online Számla 3.0 InvoiceData XML files.")
    parser.add_argument("directory", type=Path, help="directory containing the *.xml files")
    parser.add_argument("--by-month", action="store_true", help="split the summary by month of the supply date")
    args = parser.parse_args(argv)

    if not args.directory.is_dir():
        print(f"vatsum: {args.directory}: not a directory", file=sys.stderr)
        return 2
    invoices, skipped = read_directory(args.directory)
    for path, reason in skipped:
        print(f"vatsum: skipped {path.name}: {reason}", file=sys.stderr)
    write_csv(summarize(invoices, by_month=args.by_month), sys.stdout, by_month=args.by_month)
    return 1 if skipped else 0
