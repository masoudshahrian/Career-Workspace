"""CareerPilot worker entrypoint for Phase 2 queue consumption."""

from __future__ import annotations

import argparse
import os
import signal

from ingestion.logging import configure_worker_logging
from ingestion.service import run_worker
from ocr_adapter import PIPELINE_VERSION, DefaultDocumentProcessor
from persistence.config import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareerPilot OCR ingestion worker")
    parser.add_argument("--check", action="store_true", help="Validate imports/config and exit")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Recover stale leases, process at most one due run, then exit",
    )
    args = parser.parse_args(argv)

    if args.check:
        processor = DefaultDocumentProcessor()
        print(
            "worker skeleton ok: "
            f"pipeline_version={PIPELINE_VERSION} "
            f"storage_dir_set={bool(os.environ.get('STORAGE_DIR'))} "
            f"processor={type(processor).__name__}"
        )
        return 0

    settings = Settings.from_env()
    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if not args.once:
        configure_worker_logging()
    return run_worker(settings, once=args.once, stop_requested=lambda: stopping)


if __name__ == "__main__":
    raise SystemExit(main())
