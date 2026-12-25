from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("sqlalchemy")
pytest.importorskip("alembic")
pytest.importorskip("psycopg")
pytest.importorskip("redis")

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from helpers import make_text_pdf
from ingestion.jobs import claim_next_run, fail_run, recover_stale_runs
from persistence.config import Settings, normalize_database_url
from persistence.models import (
    AuditEvent,
    CandidateProfile,
    Document,
    DocumentBlock,
    DocumentPage,
    ProcessingRun,
    ProfileClaim,
    User,
)

TEST_DB = os.environ.get("CAREERPILOT_TEST_DATABASE_URL")
TEST_REDIS = os.environ.get("CAREERPILOT_TEST_REDIS_URL")
if not (TEST_DB and TEST_REDIS):
    pytest.skip(
        "set CAREERPILOT_TEST_DATABASE_URL and CAREERPILOT_TEST_REDIS_URL for integration tests",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    "audit_events",
    "profile_claims",
    "document_blocks",
    "document_pages",
    "processing_runs",
    "documents",
    "candidate_profiles",
    "user_sessions",
    "users",
)


@pytest.fixture(scope="session", autouse=True)
def migrate_database() -> None:
    env = os.environ.copy()
    additions = [str(REPO_ROOT / "packages"), str(REPO_ROOT / "apps")]
    existing = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    env["PYTHONPATH"] = os.pathsep.join(
        [part for part in additions if part not in existing] + existing
    )
    env["DATABASE_URL"] = normalize_database_url(TEST_DB)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=normalize_database_url(TEST_DB),
        redis_url=TEST_REDIS,
        storage_dir=tmp_path / "storage",
        queue_prefix=f"careerpilot-test-{uuid.uuid4().hex}",
        max_upload_bytes=20_000,
        worker_max_attempts=2,
        worker_retry_base_seconds=0.05,
        worker_poll_timeout=0.05,
        job_timeout_seconds=30,
        job_memory_mb=2048,
        worker_stale_seconds=5,
    )


@pytest.fixture
def app(settings: Settings):
    from api.main import create_app

    application = create_app(settings)
    with application.state.engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    application.state.queue.clear()
    try:
        yield application
    finally:
        application.state.queue.clear()
        application.state.engine.dispose()


def _register(client: TestClient, email: str, password: str = "password123") -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": "Synthetic User"},
    )
    assert response.status_code == 201, response.text
    return response.json()["user"]


def _pdf_bytes(tmp_path: Path, marker: str) -> bytes:
    path = make_text_pdf(
        tmp_path / f"{uuid.uuid4().hex}.pdf",
        [
            f"{marker}\nJane Example\nSoftware Engineer",
            "Experience\nExample Co 2020 - 2024",
        ],
    )
    return path.read_bytes()


def _upload_pdf(
    client: TestClient,
    data: bytes,
    *,
    filename: str = "cv.pdf",
    document_type: str = "cv",
):
    return client.post(
        "/api/v1/documents",
        files={"file": (filename, data, "application/pdf")},
        data={"document_type": document_type},
    )


def _run_worker_once(settings: Settings, timeout: int = 45) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    additions = [str(REPO_ROOT / "packages"), str(REPO_ROOT / "apps")]
    existing = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part]
    env["PYTHONPATH"] = os.pathsep.join(
        [part for part in additions if part not in existing] + existing
    )
    env.update(
        {
            "DATABASE_URL": settings.database_url,
            "REDIS_URL": settings.redis_url,
            "STORAGE_DIR": str(settings.storage_dir),
            "QUEUE_PREFIX": settings.queue_prefix,
            "MAX_UPLOAD_BYTES": str(settings.max_upload_bytes),
            "WORKER_MAX_ATTEMPTS": str(settings.worker_max_attempts),
            "WORKER_RETRY_BASE_SECONDS": str(settings.worker_retry_base_seconds),
            "WORKER_POLL_TIMEOUT": str(settings.worker_poll_timeout),
            "JOB_TIMEOUT_SECONDS": str(settings.job_timeout_seconds),
            "JOB_MEMORY_MB": str(settings.job_memory_mb),
            "WORKER_STALE_SECONDS": str(settings.worker_stale_seconds),
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", "worker.main", "--once"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def _stored_files(settings: Settings) -> list[Path]:
    root = Path(settings.storage_dir)
    if not root.exists():
        return []
    return [
        path
        for path in root.rglob("*")
        if path.is_file() and ".tmp" not in path.parts
    ]


def _db_run(app, document_id: str) -> ProcessingRun:
    with Session(app.state.engine) as session:
        run = session.scalar(
            select(ProcessingRun).where(
                ProcessingRun.document_id == uuid.UUID(document_id)
            )
        )
        assert run is not None
        return run


def test_upload_to_worker_to_pages_blocks_and_duplicate_warning(app, settings, tmp_path):
    marker = "SYNTHETIC_CV_MARKER_" + uuid.uuid4().hex[:10]
    pdf = _pdf_bytes(tmp_path, marker)
    expected_sha = hashlib.sha256(pdf).hexdigest()
    client = TestClient(app)
    _register(client, "flow@example.test")

    response = _upload_pdf(client, pdf)
    assert response.status_code == 201, response.text
    body = response.json()
    document_id = body["id"]
    assert body["status"] == "uploaded"
    assert body["sha256"] == expected_sha
    assert body["mime_type"] == "application/pdf"
    assert body["original_filename"] == "cv.pdf"
    assert body["duplicate_of"] is None
    assert body["latest_run"]["status"] == "queued"
    assert body["latest_run"]["attempts"] == 0

    stored = _stored_files(settings)
    assert len(stored) == 1
    with Session(app.state.engine) as session:
        document = session.get(Document, uuid.UUID(document_id))
        assert document is not None
        assert (Path(settings.storage_dir) / document.storage_key).is_file()

    worker_result = _run_worker_once(settings)
    worker_output = worker_result.stdout + worker_result.stderr
    assert "job_finished" in worker_output
    assert marker not in worker_output

    status = client.get(f"/api/v1/documents/{document_id}/status")
    assert status.status_code == 200
    status_body = status.json()
    assert status_body["status"] == "processed"
    run = status_body["latest_run"]
    assert run["status"] == "succeeded"
    assert run["attempts"] == 1 and run["max_attempts"] == 2
    assert run["engine"] == "native"
    assert run["error_code"] is None
    assert run["metrics"]["dead_letter"] is False
    assert status_body["page_count"] == 2
    assert status_body["block_count"] >= 2

    detail = client.get(f"/api/v1/documents/{document_id}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert len(detail_body["pages"]) == 2
    assert detail_body["pages"][0]["text_origin"] == "text_layer"
    assert detail_body["pages"][0]["confidence"] is None
    blocks = detail_body["pages"][0]["blocks"]
    assert blocks and blocks[0]["source"] == "text_layer"
    assert blocks[0]["bbox"] is not None and len(blocks[0]["bbox"]) == 4
    page_one_text = "\n".join(block["text"] for block in blocks)
    assert marker in page_one_text
    assert all(block["confidence"] is None for block in blocks)

    with Session(app.state.engine) as session:
        page_count = session.scalar(select(func.count()).select_from(DocumentPage))
        block_count = session.scalar(select(func.count()).select_from(DocumentBlock))
        actions = set(session.scalars(select(AuditEvent.action)).all())
        audit_rows = session.scalars(select(AuditEvent)).all()
    assert page_count == 2
    assert block_count == detail_body["block_count"]
    assert {"document.uploaded", "processing.started", "processing.succeeded"} <= actions
    assert all(marker not in str(row.before_state) + str(row.after_state) for row in audit_rows)

    # A duplicate queue wakeup or worker restart must not claim or persist twice.
    second_worker = _run_worker_once(settings)
    assert marker not in (second_worker.stdout + second_worker.stderr)
    status_after = client.get(f"/api/v1/documents/{document_id}/status").json()
    assert status_after["latest_run"]["attempts"] == 1
    assert status_after["page_count"] == 2
    assert status_after["block_count"] == detail_body["block_count"]

    app.state.queue.clear()
    app.state.queue.enqueue("wakeup-probe")
    assert app.state.queue.pop(timeout=0.2) == "wakeup-probe"

    # Same-user hash duplicate warning; cross-user uploads are scoped by profile.
    duplicate = _upload_pdf(client, pdf, filename="second.pdf")
    assert duplicate.status_code == 201
    assert duplicate.json()["duplicate_of"] == document_id
    assert duplicate.json()["original_filename"] == "second.pdf"

    listed = client.get("/api/v1/documents")
    assert listed.status_code == 200
    assert len(listed.json()["documents"]) == 2
    ready = client.get("/ready")
    assert ready.status_code == 200 and ready.json() == {
        "status": "ready",
        "database": True,
        "redis": True,
    }


def test_auth_ownership_isolation_and_hard_delete_cascade(app, settings, tmp_path):
    marker = "SYNTHETIC_OWNER_MARKER_" + uuid.uuid4().hex[:8]
    pdf = _pdf_bytes(tmp_path, marker)
    alice = TestClient(app)
    bob = TestClient(app)
    anonymous = TestClient(app)

    register_alice = alice.post(
        "/api/v1/auth/register",
        json={"email": "Alice@Example.Test", "password": "password123"},
    )
    assert register_alice.status_code == 201
    assert register_alice.json()["user"]["email"] == "alice@example.test"
    cookie_header = register_alice.headers.get("set-cookie", "").lower()
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header
    assert "path=/" in cookie_header

    duplicate_register = bob.post(
        "/api/v1/auth/register",
        json={"email": "alice@example.test", "password": "password123"},
    )
    assert duplicate_register.status_code == 409
    assert duplicate_register.json()["detail"]["code"] == "EMAIL_TAKEN"
    _register(bob, "bob@example.test")

    with Session(app.state.engine) as session:
        user = session.scalar(select(User).where(User.email == "alice@example.test"))
        assert user is not None
        assert user.password_hash and user.password_hash.startswith("scrypt$")
        assert "password123" not in user.password_hash
        profile = session.scalar(
            select(CandidateProfile).where(CandidateProfile.user_id == user.id)
        )
        assert profile is not None

    assert anonymous.get("/api/v1/documents").status_code == 401
    assert anonymous.post("/api/v1/documents").status_code == 401

    bad_login = TestClient(app).post(
        "/api/v1/auth/login",
        json={"email": "alice@example.test", "password": "wrong-password"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["detail"]["code"] == "INVALID_CREDENTIALS"
    login_client = TestClient(app)
    login = login_client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.test", "password": "password123"},
    )
    assert login.status_code == 200
    assert login_client.get("/api/v1/auth/me").status_code == 200
    assert login_client.post("/api/v1/auth/logout").status_code == 200
    assert login_client.get("/api/v1/auth/me").status_code == 401

    alice_doc = _upload_pdf(alice, pdf)
    assert alice_doc.status_code == 201
    alice_doc_id = alice_doc.json()["id"]
    alice_blob = _stored_files(settings)[0]
    with Session(app.state.engine) as session:
        alice_document = session.get(Document, uuid.UUID(alice_doc_id))
        assert alice_document is not None
        alice_key = alice_document.storage_key

    assert bob.get("/api/v1/documents").json()["documents"] == []
    for path in (
        f"/api/v1/documents/{alice_doc_id}",
        f"/api/v1/documents/{alice_doc_id}/status",
    ):
        response = bob.get(path)
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "DOCUMENT_NOT_FOUND"
    bob_delete = bob.delete(f"/api/v1/documents/{alice_doc_id}")
    assert bob_delete.status_code == 404
    assert alice_blob.is_file()
    assert alice.get(f"/api/v1/documents/{alice_doc_id}").status_code == 200

    alice_duplicate = _upload_pdf(alice, pdf, filename="copy.pdf")
    assert alice_duplicate.json()["duplicate_of"] == alice_doc_id
    bob_copy = _upload_pdf(bob, pdf, filename="bob-copy.pdf")
    assert bob_copy.status_code == 201
    assert bob_copy.json()["duplicate_of"] is None
    bob_doc_id = bob_copy.json()["id"]

    # Process Alice's first document, then attach a claim to prove deletion cascades.
    _run_worker_once(settings)
    with Session(app.state.engine) as session:
        document = session.get(Document, uuid.UUID(alice_doc_id))
        assert document is not None and document.status == "processed"
        page = session.scalar(
            select(DocumentPage).where(DocumentPage.document_id == document.id)
        )
        block = session.scalar(
            select(DocumentBlock).where(DocumentBlock.page_id == page.id)
        )
        claim = ProfileClaim(
            profile_id=document.profile_id,
            document_id=document.id,
            document_block_id=block.id,
            field_path="contact.full_name",
            raw_value="Jane Example",
            method="rule",
            extractor_version="test-v1",
        )
        session.add(claim)
        session.commit()

    bob_deleted = bob.delete(f"/api/v1/documents/{bob_doc_id}")
    assert bob_deleted.status_code == 200
    with Session(app.state.engine) as session:
        assert session.get(Document, uuid.UUID(bob_doc_id)) is None
    # Bob's stored object is gone; Alice's two blobs remain.
    remaining_keys = {path.relative_to(settings.storage_dir).as_posix() for path in _stored_files(settings)}
    assert alice_key in remaining_keys
    assert len(remaining_keys) == 2

    deleted = alice.delete(f"/api/v1/documents/{alice_doc_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"status": "deleted", "document_id": alice_doc_id}
    assert not alice_blob.exists()
    with Session(app.state.engine) as session:
        assert session.get(Document, uuid.UUID(alice_doc_id)) is None
        assert (
            session.scalar(
                select(func.count())
                .select_from(ProcessingRun)
                .where(ProcessingRun.document_id == uuid.UUID(alice_doc_id))
            )
            == 0
        )
        assert session.scalar(select(func.count()).select_from(DocumentPage)) == 0
        assert session.scalar(select(func.count()).select_from(DocumentBlock)) == 0
        assert session.scalar(select(func.count()).select_from(ProfileClaim)) == 0
        delete_audits = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "document.deleted")
        ).all()
        assert len(delete_audits) == 2
        assert all("sha256" in (event.before_state or {}) for event in delete_audits)
    assert alice.get(f"/api/v1/documents/{alice_doc_id}").status_code == 404
    assert alice.delete(f"/api/v1/documents/{alice_doc_id}").status_code == 404

    # Delete Alice's remaining duplicate so storage is empty too.
    remaining_id = alice_duplicate.json()["id"]
    assert alice.delete(f"/api/v1/documents/{remaining_id}").status_code == 200
    with Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(ProcessingRun)) == 0
    assert _stored_files(settings) == []


def test_upload_validation_corrupt_refusal_and_no_retry(app, settings, tmp_path):
    client = TestClient(app)
    _register(client, "validation@example.test")
    valid_pdf = _pdf_bytes(tmp_path, "SYNTHETIC_VALIDATION_MARKER")

    cases = [
        (
            {"file": ("payload.exe", b"MZ-not-allowed", "application/octet-stream")},
            {},
            415,
            "UNSUPPORTED_FORMAT",
        ),
        (
            {"file": ("cv.pdf", valid_pdf, "text/plain")},
            {},
            415,
            "MIME_MISMATCH",
        ),
        (
            {"file": ("empty.pdf", b"", "application/pdf")},
            {},
            400,
            "EMPTY_FILE",
        ),
        (
            {"file": ("huge.pdf", b"%PDF-" + b"A" * 25_000, "application/pdf")},
            {},
            413,
            "FILE_TOO_LARGE",
        ),
        (
            {"file": ("fake.pdf", b"not a pdf", "application/pdf")},
            {},
            415,
            "FORMAT_MISMATCH",
        ),
        (
            {"file": ("cv.pdf", valid_pdf, "application/pdf")},
            {"document_type": "passport"},
            422,
            "INVALID_DOCUMENT_TYPE",
        ),
    ]
    for files, data, status_code, code in cases:
        response = client.post("/api/v1/documents", files=files, data=data)
        assert response.status_code == status_code, response.text
        assert response.json()["detail"]["code"] == code
    assert _stored_files(settings) == []

    corrupt = client.post(
        "/api/v1/documents",
        files={"file": ("corrupt.pdf", b"%PDF-1.4\ncorrupt body", "application/pdf")},
        data={"document_type": "cv"},
    )
    assert corrupt.status_code == 201
    corrupt_id = corrupt.json()["id"]
    assert corrupt.json()["status"] == "uploaded"

    started = time.perf_counter()
    _run_worker_once(settings)
    assert time.perf_counter() - started < 20

    status = client.get(f"/api/v1/documents/{corrupt_id}/status").json()
    assert status["status"] == "refused"
    run = status["latest_run"]
    assert run["status"] == "refused"
    assert run["attempts"] == 1
    assert run["error_code"] == "UNREADABLE_FILE"
    assert run["metrics"]["dead_letter"] is False
    assert status["page_count"] == 0 and status["block_count"] == 0
    assert client.get(f"/api/v1/documents/{corrupt_id}").json()["pages"] == []

    _run_worker_once(settings)
    status_again = client.get(f"/api/v1/documents/{corrupt_id}/status").json()
    assert status_again["latest_run"]["attempts"] == 1
    with Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(DocumentPage)) == 0


def test_stale_recovery_retry_and_dead_letter_state(app, settings, tmp_path):
    marker = "SYNTHETIC_RETRY_MARKER_" + uuid.uuid4().hex[:8]
    pdf = _pdf_bytes(tmp_path, marker)
    client = TestClient(app)
    _register(client, "retry@example.test")

    # Duplicate queue wakeups are harmless: DB claim is idempotent.
    first = _upload_pdf(client, pdf, filename="first.pdf")
    assert first.status_code == 201
    first_id = first.json()["id"]
    first_run = _db_run(app, first_id)
    app.state.queue.enqueue(str(first_run.id))
    app.state.queue.enqueue(str(first_run.id))
    _run_worker_once(settings)
    _run_worker_once(settings)
    first_status = client.get(f"/api/v1/documents/{first_id}/status").json()
    assert first_status["status"] == "processed"
    assert first_status["latest_run"]["attempts"] == 1
    assert first_status["page_count"] == 2

    # Worker crash/stale lease: requeue without duplicating claims or evidence.
    second = _upload_pdf(client, pdf, filename="second.pdf")
    second_id = second.json()["id"]
    with Session(app.state.engine) as session:
        claimed = claim_next_run(session)
        assert claimed is not None and claimed.document_id == uuid.UUID(second_id)
        assert claim_next_run(session) is None
    with Session(app.state.engine) as session:
        run = session.scalar(
            select(ProcessingRun).where(ProcessingRun.document_id == uuid.UUID(second_id))
        )
        run.started_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        session.commit()
    with Session(app.state.engine) as session:
        recovered = recover_stale_runs(session, stale_seconds=5)
        assert recovered == {"requeued": 1, "failed": 0}
    with Session(app.state.engine) as session:
        run = session.scalar(
            select(ProcessingRun).where(ProcessingRun.document_id == uuid.UUID(second_id))
        )
        assert run.status == "queued" and run.attempts == 1 and run.error_code == "WORKER_TIMEOUT"
    _run_worker_once(settings)
    second_status = client.get(f"/api/v1/documents/{second_id}/status").json()
    assert second_status["status"] == "processed"
    assert second_status["latest_run"]["attempts"] == 2
    assert second_status["page_count"] == 2
    with Session(app.state.engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(DocumentPage)
                .where(DocumentPage.document_id == uuid.UUID(second_id))
            )
            == 2
        )

    # Exhausted retries become a visible failed/dead-letter state.
    third = _upload_pdf(client, pdf, filename="third.pdf")
    third_id = third.json()["id"]
    with Session(app.state.engine) as session:
        run = session.scalar(
            select(ProcessingRun).where(ProcessingRun.document_id == uuid.UUID(third_id))
        )
        document = session.get(Document, uuid.UUID(third_id))
        run.status = "running"
        run.attempts = run.max_attempts
        run.started_at = datetime.now(timezone.utc) - timedelta(seconds=60)
        document.status = "processing"
        session.commit()
    with Session(app.state.engine) as session:
        recovered = recover_stale_runs(session, stale_seconds=5)
        assert recovered == {"requeued": 0, "failed": 1}
    third_status = client.get(f"/api/v1/documents/{third_id}/status").json()
    assert third_status["status"] == "failed"
    third_run = third_status["latest_run"]
    assert third_run["status"] == "failed"
    assert third_run["error_code"] == "WORKER_TIMEOUT"
    assert third_run["attempts"] == 2 and third_run["max_attempts"] == 2
    assert third_run["metrics"]["dead_letter"] is True
    _run_worker_once(settings)
    assert client.get(f"/api/v1/documents/{third_id}/status").json()["latest_run"]["attempts"] == 2

    # Retryable worker failure schedules a backoff retry that later succeeds.
    fourth = _upload_pdf(client, pdf, filename="fourth.pdf")
    fourth_id = fourth.json()["id"]
    with Session(app.state.engine) as session:
        claimed = claim_next_run(session)
        assert claimed is not None and claimed.document_id == uuid.UUID(fourth_id)
    with Session(app.state.engine) as session:
        outcome = fail_run(
            session,
            claimed.run_id,
            error_code="WORKER_ERROR",
            error_message="Simulated retryable worker failure",
            retryable=True,
            retry_base_seconds=0.05,
        )
        assert outcome == "requeued"
    with Session(app.state.engine) as session:
        run = session.scalar(
            select(ProcessingRun).where(ProcessingRun.document_id == uuid.UUID(fourth_id))
        )
        assert run.status == "queued" and run.attempts == 1 and run.error_code == "WORKER_ERROR"
    time.sleep(0.12)
    _run_worker_once(settings)
    fourth_status = client.get(f"/api/v1/documents/{fourth_id}/status").json()
    assert fourth_status["status"] == "processed"
    assert fourth_status["latest_run"]["attempts"] == 2
    assert fourth_status["latest_run"]["error_code"] is None
