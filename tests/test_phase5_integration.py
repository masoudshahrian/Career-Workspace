from __future__ import annotations

import os
import subprocess
import sys
import uuid
from dataclasses import replace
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

from persistence.config import Settings, normalize_database_url
from persistence.models import (
    AuditEvent,
    CandidateProfile,
    Document,
    JobApplication,
    JobDescription,
    ProfileClaim,
    User,
)

TEST_DB = os.environ.get("CAREERPILOT_TEST_DATABASE_URL")
TEST_REDIS = os.environ.get("CAREERPILOT_TEST_REDIS_URL", "redis://localhost:6379/0")
if not (TEST_DB and TEST_REDIS):
    pytest.skip(
        "set CAREERPILOT_TEST_DATABASE_URL and CAREERPILOT_TEST_REDIS_URL for Phase 5 integration tests",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    "audit_events",
    "job_applications",
    "job_descriptions",
    "links",
    "skills",
    "certifications",
    "projects",
    "educations",
    "experiences",
    "profile_field_claims",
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
        queue_prefix=f"careerpilot-test5-{uuid.uuid4().hex}",
        max_upload_bytes=1_000_000,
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


def _register(client: TestClient, email: str) -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": "Synthetic User"},
    )
    assert response.status_code == 201, response.text
    return response.json()["user"]


def _upload_txt(client: TestClient, filename: str, body: bytes = b"Jane Example\nSoftware Engineer\n"):
    return client.post(
        "/api/v1/documents",
        files={"file": (filename, body, "text/plain")},
        data={"document_type": "cv"},
    )


def _stored_files(settings: Settings) -> list[Path]:
    root = Path(settings.storage_dir)
    if not root.exists():
        return []
    return [path for path in root.rglob("*") if path.is_file() and ".tmp" not in path.parts]


def test_auth_rate_limit_returns_429(app, settings: Settings):
    from api.main import create_app

    limited_settings = replace(
        settings,
        auth_rate_limit_per_minute=2,
        queue_prefix=f"careerpilot-ratelimit-{uuid.uuid4().hex}",
    )
    limited = create_app(limited_settings)
    try:
        with limited.state.engine.begin() as conn:
            conn.execute(text(f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
        client = TestClient(limited)
        _register(client, "limit@example.test")
        for _ in range(2):
            response = client.post(
                "/api/v1/auth/login",
                json={"email": "limit@example.test", "password": "wrong-password"},
            )
            assert response.status_code == 401
        third = client.post(
            "/api/v1/auth/login",
            json={"email": "limit@example.test", "password": "password123"},
        )
        assert third.status_code == 429
        assert third.json()["detail"]["code"] == "RATE_LIMITED"
    finally:
        limited.state.queue.clear()
        limited.state.engine.dispose()


def test_account_export_and_delete_removes_data_and_stored_files(app, settings: Settings):
    client = TestClient(app)
    _register(client, "account@example.test")
    claim = client.post(
        "/api/v1/profile/claims",
        json={"field_path": "skill.entry", "normalized_value": {"name": "Python"}},
    )
    assert claim.status_code == 201
    uploaded = _upload_txt(client, "cv.txt")
    assert uploaded.status_code == 201, uploaded.text
    job = client.post(
        "/api/v1/jobs",
        json={"title": "Backend Engineer", "company": "Example Corp", "text": "Requirements:\n- Python"},
    )
    assert job.status_code == 201
    application = client.post(
        "/api/v1/applications",
        json={"job_description_id": job.json()["job"]["id"], "status": "saved"},
    )
    assert application.status_code == 201
    assert len(_stored_files(settings)) == 1

    exported = client.get("/api/v1/account/export")
    assert exported.status_code == 200, exported.text
    export_body = exported.json()
    assert export_body["schema_version"] == "careerpilot-account-export-v1"
    assert export_body["user"]["email"] == "account@example.test"
    assert len(export_body["claims"]) >= 1
    assert len(export_body["documents"]) == 1
    assert len(export_body["jobs"]) == 1
    assert len(export_body["applications"]) == 1

    wrong = client.post("/api/v1/account/delete", json={"password": "wrong-password"})
    assert wrong.status_code == 401
    assert wrong.json()["detail"]["code"] == "INVALID_CREDENTIALS"

    deleted = client.post("/api/v1/account/delete", json={"password": "password123"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"status": "deleted"}
    assert client.get("/api/v1/auth/me").status_code == 401
    assert _stored_files(settings) == []
    with Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0
        assert session.scalar(select(func.count()).select_from(CandidateProfile)) == 0
        assert session.scalar(select(func.count()).select_from(ProfileClaim)) == 0
        assert session.scalar(select(func.count()).select_from(Document)) == 0
        assert session.scalar(select(func.count()).select_from(JobDescription)) == 0
        assert session.scalar(select(func.count()).select_from(JobApplication)) == 0
        actions = set(session.scalars(select(AuditEvent.action)).all())
    assert "user.deleted" in actions


def test_retention_purge_removes_old_documents_and_their_files(app, settings: Settings):
    from ingestion.retention import purge_expired_documents

    client = TestClient(app)
    _register(client, "retention@example.test")
    old_upload = _upload_txt(client, "old.txt")
    new_upload = _upload_txt(client, "new.txt")
    assert old_upload.status_code == 201 and new_upload.status_code == 201
    old_id = uuid.UUID(old_upload.json()["id"])
    new_id = uuid.UUID(new_upload.json()["id"])
    now = datetime.now(timezone.utc)
    with Session(app.state.engine) as session:
        old_document = session.get(Document, old_id)
        assert old_document is not None
        old_document.uploaded_at = now - timedelta(days=400)
        session.commit()
    assert len(_stored_files(settings)) == 2

    result = purge_expired_documents(
        app.state.session_factory,
        settings,
        older_than_days=365,
        now=now,
    )
    assert result["purged"] == 1
    assert result["older_than_days"] == 365
    with Session(app.state.engine) as session:
        assert session.get(Document, old_id) is None
        assert session.get(Document, new_id) is not None
        actions = set(session.scalars(select(AuditEvent.action)).all())
    assert "document.retention_purged" in actions
    assert len(_stored_files(settings)) == 1