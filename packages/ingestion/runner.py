"""Isolated child-process entrypoint that runs the OCR adapter under resource limits."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from ocr_adapter import DefaultDocumentProcessor, DocumentType
from ocr_adapter._internal import AdapterLimits

from .results import result_to_dict


def _apply_resource_limits(*, cpu_seconds: int, memory_mb: int) -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover - POSIX target; no-op elsewhere
        return
    try:
        cpu = max(1, int(cpu_seconds))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
    except (ValueError, OSError):
        pass
    try:
        memory = max(256, int(memory_mb)) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    except (ValueError, OSError):
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareerPilot isolated OCR job runner")
    parser.add_argument("--input", required=True)
    parser.add_argument("--document-type", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--memory-mb", type=int, default=1536)
    parser.add_argument("--max-file-bytes", type=int, default=50 * 1024 * 1024)
    args = parser.parse_args(argv)

    _apply_resource_limits(cpu_seconds=args.timeout_seconds, memory_mb=args.memory_mb)
    output_path = Path(args.output)
    temp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    try:
        limits = AdapterLimits(max_file_bytes=args.max_file_bytes)
        processor = DefaultDocumentProcessor(limits=limits)
        result = processor.process(Path(args.input), DocumentType(args.document_type))
        payload = result_to_dict(result)
        temp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temp_path, output_path)
        return 0
    except Exception as exc:  # noqa: BLE001 - child reports only the exception type
        temp_path.unlink(missing_ok=True)
        sys.stderr.write(f"runner_error={type(exc).__name__}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
