"""Worker entrypoint skeleton.

Queue consumption, persistence, and job lifecycle are intentionally Phase 2.
"""

from __future__ import annotations

import argparse
import os
import signal
import time

from ocr_adapter import PIPELINE_VERSION, DefaultDocumentProcessor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareerPilot OCR worker (Phase 1 skeleton)")
    parser.add_argument("--check", action="store_true", help="Validate imports/config and exit")
    args = parser.parse_args(argv)

    processor = DefaultDocumentProcessor()
    if args.check:
        print(
            "worker skeleton ok: "
            f"pipeline_version={PIPELINE_VERSION} "
            f"storage_dir_set={bool(os.environ.get('STORAGE_DIR'))} "
            f"processor={type(processor).__name__}"
        )
        return 0

    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    print("CareerPilot worker skeleton idle; queue consumption is not implemented until Phase 2")
    while not stopping:
        time.sleep(1.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
