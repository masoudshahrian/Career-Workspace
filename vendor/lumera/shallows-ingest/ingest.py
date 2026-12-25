#!/usr/bin/env python3
"""Lumera fact ingestion.

Usage:
    python ingest.py INPUT_FOLDER OUTPUT.csv

Discovers every file under INPUT_FOLDER recursively, extracts traceable
facts, and writes the ten-column facts CSV. Unsupported or unreadable files
are refused explicitly (one file-summary row each) - never guessed.

Exit codes: 0 = CSV written, 2 = input folder missing, 3 = no file readable.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# make the package importable when running `python ingest.py` from anywhere
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.pipeline import ingest_folder  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract traceable facts from a folder of mixed documents."
    )
    parser.add_argument("input_folder", type=Path, help="folder to scan (read-only)")
    parser.add_argument("output_csv", type=Path, help="facts CSV to write")
    parser.add_argument("--quiet", action="store_true", help="only print errors")
    parser.add_argument("--diagnostics", type=Path, default=None,
                        help="optional folder: save per-image preprocessing candidates "
                             "and OCR candidate comparison data")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.input_folder.exists():
        print(f"error: input folder not found: {args.input_folder}", file=sys.stderr)
        return 2
    started = time.perf_counter()
    registry = None
    if args.diagnostics:
        from core.registry import Registry, default_extractors

        registry = Registry(default_extractors(diagnostics_dir=args.diagnostics))
    if registry is None:
        result = ingest_folder(args.input_folder, args.output_csv)
    else:
        result = ingest_folder(args.input_folder, args.output_csv, registry=registry)
    elapsed = time.perf_counter() - started

    if not args.quiet:
        print(f"input : {result.input_folder}")
        print(f"output: {result.output_csv}")
        print(f"files : {len(result.outcomes)} "
              f"({len(result.read_files)} read, {len(result.refused_files)} refused)")
        for outcome in result.outcomes:
            suffix = f" - {outcome.reason}" if outcome.reason else ""
            print(f"  [{outcome.status:7}] {outcome.path.name}: "
                  f"{outcome.fact_count} facts{suffix}")
        print(f"facts : {len(result.facts)} (+{len(result.summaries)} file summaries)")
        print(f"time  : {elapsed:.3f} s")
    if not result.ok:
        print("error: no file could be read", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    # Unicode file names must not crash the report on a legacy console.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass
    raise SystemExit(main())
