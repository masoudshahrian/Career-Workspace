"""Worker execution of claimed processing runs in an isolated subprocess."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import redis
from sqlalchemy.orm import Session, sessionmaker

from persistence.config import Settings
from persistence.db import make_engine, make_session_factory

from .jobs import (
    ClaimedRun,
    claim_next_run,
    complete_run,
    fail_run,
    recover_stale_runs,
)
from .logging import configure_worker_logging
from .queue import RedisJobQueue
from .storage import LocalObjectStorage, StorageError

logger = logging.getLogger(__name__)


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    root = Path(__file__).resolve().parents[2]
    additions = [str(root / "packages"), str(root / "apps")]
    existing = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    env["PYTHONPATH"] = os.pathsep.join(
        [part for part in additions if part not in existing] + existing
    )
    return env


def _kill_process_tree(process: subprocess.Popen[str]) -> None:
    try:
        if os.name != "nt":
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        else:  # pragma: no cover - target container is Linux
            process.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.communicate(timeout=5)
    except Exception:
        pass


def _run_child(
    *, input_path: Path, document_type: str, settings: Settings
) -> tuple[str, dict | None]:
    """Return (outcome, result_dict) where outcome is ok/timeout/error."""

    with tempfile.TemporaryDirectory(prefix="careerpilot-job-") as temp_dir:
        output_path = Path(temp_dir) / "result.json"
        command = [
            sys.executable,
            "-m",
            "ingestion.runner",
            "--input",
            str(input_path),
            "--document-type",
            document_type,
            "--output",
            str(output_path),
            "--timeout-seconds",
            str(settings.job_timeout_seconds),
            "--memory-mb",
            str(settings.job_memory_mb),
            "--max-file-bytes",
            str(settings.max_upload_bytes),
        ]
        popen_kwargs: dict = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "env": _subprocess_env(),
        }
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True
        process = subprocess.Popen(command, **popen_kwargs)
        try:
            _stdout, _stderr = process.communicate(timeout=settings.job_timeout_seconds)
        except subprocess.TimeoutExpired:
            _kill_process_tree(process)
            return "timeout", None
        if process.returncode != 0:
            return "error", None
        if not output_path.exists():
            return "error", None
        try:
            data = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return "error", None
        if not isinstance(data, dict) or data.get("status") not in {
            "processed",
            "partial",
            "refused",
        }:
            return "error", None
        return "ok", data


def execute_claimed_run(
    session_factory: sessionmaker[Session],
    settings: Settings,
    claim: ClaimedRun,
) -> str:
    started = time.perf_counter()
    storage = LocalObjectStorage(settings.storage_dir)
    try:
        input_path = storage.path_for(claim.storage_key)
    except StorageError:
        logger.warning(
            "job_storage_key_invalid",
            extra={"run_id": str(claim.run_id), "document_id": str(claim.document_id)},
        )
        with session_factory() as session:
            outcome = fail_run(
                session,
                claim.run_id,
                error_code="STORAGE_ERROR",
                error_message="Stored object path is invalid",
                retryable=False,
                retry_base_seconds=settings.worker_retry_base_seconds,
            )
        return outcome
    if not input_path.is_file():
        with session_factory() as session:
            outcome = fail_run(
                session,
                claim.run_id,
                error_code="STORAGE_ERROR",
                error_message="Stored object is missing",
                retryable=False,
                retry_base_seconds=settings.worker_retry_base_seconds,
            )
        logger.warning(
            "job_storage_missing",
            extra={"run_id": str(claim.run_id), "document_id": str(claim.document_id)},
        )
        return outcome

    outcome, result = _run_child(
        input_path=input_path,
        document_type=claim.document_type,
        settings=settings,
    )
    duration_ms = int(round((time.perf_counter() - started) * 1000))

    with session_factory() as session:
        try:
            if outcome == "ok" and result is not None:
                final_state = complete_run(session, claim.run_id, result)
                error_code = result.get("error_code")
                status = result.get("status")
            elif outcome == "timeout":
                final_state = fail_run(
                    session,
                    claim.run_id,
                    error_code="WORKER_TIMEOUT",
                    error_message="Processing exceeded configured worker timeout",
                    retryable=True,
                    retry_base_seconds=settings.worker_retry_base_seconds,
                )
                status = None
                error_code = "WORKER_TIMEOUT"
            else:
                final_state = fail_run(
                    session,
                    claim.run_id,
                    error_code="WORKER_ERROR",
                    error_message="Isolated processing job exited without a valid result",
                    retryable=True,
                    retry_base_seconds=settings.worker_retry_base_seconds,
                )
                status = None
                error_code = "WORKER_ERROR"
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            logger.error(
                "job_persistence_error",
                extra={
                    "run_id": str(claim.run_id),
                    "document_id": str(claim.document_id),
                    "error_code": type(exc).__name__,
                },
            )
            return "error"

    logger.info(
        "job_finished",
        extra={
            "run_id": str(claim.run_id),
            "document_id": str(claim.document_id),
            "status": status or final_state,
            "outcome": final_state,
            "error_code": error_code,
            "duration_ms": duration_ms,
            "attempts": claim.attempts,
        },
    )
    return final_state


def process_one(
    session_factory: sessionmaker[Session],
    settings: Settings,
    queue: RedisJobQueue | None = None,
) -> str | None:
    """Recover stale leases and process at most one due queued run."""

    with session_factory() as session:
        recover_stale_runs(session, stale_seconds=settings.worker_stale_seconds)
    with session_factory() as session:
        claim = claim_next_run(session)
    if claim is None:
        return None
    return execute_claimed_run(session_factory, settings, claim)


def run_worker(
    settings: Settings,
    *,
    once: bool = False,
    stop_requested=None,
) -> int:
    configure_worker_logging()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)
    queue = RedisJobQueue.from_url(settings.redis_url, prefix=settings.queue_prefix)
    logger.info("worker_started", extra={"status": "starting"})
    try:
        while True:
            if stop_requested is not None and stop_requested():
                break
            try:
                outcome = process_one(session_factory, settings, queue)
            except redis.RedisError:
                logger.warning("worker_redis_unavailable", extra={"outcome": "db_poll"})
                time.sleep(max(0.05, settings.worker_poll_timeout))
                continue
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "worker_loop_error",
                    extra={"error_code": type(exc).__name__},
                )
                time.sleep(max(0.05, settings.worker_poll_timeout))
                continue
            if outcome is not None:
                if once:
                    return 0
                continue
            if once:
                return 0
            try:
                queue.pop(timeout=settings.worker_poll_timeout)
            except redis.RedisError:
                time.sleep(max(0.05, settings.worker_poll_timeout))
    finally:
        engine.dispose()
        logger.info("worker_stopped", extra={"status": "stopped"})
    return 0
