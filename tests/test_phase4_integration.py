from __future__ import annotations

import os
import subprocess
import sys
import uuid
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
from persistence.models import AuditEvent, JobDescription

TEST_DB = os.environ.get("CAREERPILOT_TEST_DATABASE_URL")
TEST_REDIS = os.environ.get("CAREERPILOT_TEST_REDIS_URL", "redis://localhost:6379/0")
if not TEST_DB:
    pytest.skip(
        "set CAREERPILOT_TEST_DATABASE_URL for Phase 4 integration tests",
        allow_module_level=True,
    )

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    "audit_events",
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
        queue_prefix=f"careerpilot-test4-{uuid.uuid4().hex}",
    )


@pytest.fixture
def app(settings: Settings):
    from api.main import create_app

    application = create_app(settings)
    with application.state.engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    try:
        yield application
    finally:
        application.state.engine.dispose()


def _register(client: TestClient, email: str) -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": "Synthetic User"},
    )
    assert response.status_code == 201, response.text
    return response.json()["user"]


def _manual_skill(client: TestClient, name: str) -> str:
    response = client.post(
        "/api/v1/profile/claims",
        json={"field_path": "skill.entry", "normalized_value": {"name": name}},
    )
    assert response.status_code == 201, response.text
    return response.json()["claim"]["id"]


def test_job_matching_citations_gaps_export_refresh_delete_and_ownership(app):
    alice = TestClient(app)
    bob = TestClient(app)
    _register(alice, "alice@example.test")
    _register(bob, "bob@example.test")

    python_claim_id = _manual_skill(alice, "Python")
    sql_claim_id = _manual_skill(alice, "SQL")
    experience = alice.post(
        "/api/v1/profile/claims",
        json={
            "field_path": "experience.entry",
            "normalized_value": {
                "title": "Software Engineer",
                "company": "Example Co",
                "description": "Built REST APIs and Docker services with Python and SQL.",
                "start_year": 2020,
                "end_year": 2022,
                "date_precision": "year",
            },
        },
    )
    assert experience.status_code == 201, experience.text
    experience_claim_id = experience.json()["claim"]["id"]

    jd_text = (
        "Requirements:\n"
        "- Python and SQL\n"
        "- Docker\n"
        "- Kubernetes\n"
        "- Terraform\n"
    )
    created = alice.post(
        "/api/v1/jobs",
        json={"title": "Backend Engineer", "company": "Example Corp", "text": jd_text},
    )
    assert created.status_code == 201, created.text
    job = created.json()["job"]
    job_id = job["id"]
    analysis = job["analysis"]
    assert analysis["matched_count"] >= 3
    assert analysis["gap_count"] >= 2
    matched_labels = {item["label"] for item in analysis["matched"]}
    gap_labels = {item["label"] for item in analysis["gaps"]}
    assert {"Python", "SQL", "Docker"} <= matched_labels
    assert "Kubernetes" in gap_labels and "Terraform" in gap_labels
    for item in analysis["matched"]:
        for source in item["sources"]:
            assert source["claim_id"]
            assert source["field_path"]
    python_source_claims = {
        source["claim_id"]
        for item in analysis["matched"]
        if item["label"] == "Python"
        for source in item["sources"]
    }
    assert python_source_claims & {python_claim_id, experience_claim_id}

    listed = alice.get("/api/v1/jobs")
    assert listed.status_code == 200
    assert len(listed.json()["jobs"]) == 1
    assert listed.json()["jobs"][0]["id"] == job_id
    detail = alice.get(f"/api/v1/jobs/{job_id}")
    assert detail.status_code == 200
    assert detail.json()["job"]["raw_text"] == jd_text.strip()

    # Profile export includes only reviewed canonical data plus schema metadata.
    exported = alice.get("/api/v1/profile/export")
    assert exported.status_code == 200
    assert "attachment" in exported.headers.get("content-disposition", "")
    export_body = exported.json()
    assert export_body["schema_version"] == "careerpilot-profile-v1"
    assert "exported_at" in export_body
    assert {row["name"] for row in export_body["skills"]} == {"Python", "SQL"}
    assert export_body["pending_claims"] == 0

    # Another user cannot read, refresh, or delete Alice's job.
    assert bob.get("/api/v1/jobs").json()["jobs"] == []
    assert bob.get(f"/api/v1/jobs/{job_id}").status_code == 404
    assert bob.post(f"/api/v1/jobs/{job_id}/analyze").status_code == 404
    assert bob.delete(f"/api/v1/jobs/{job_id}").status_code == 404
    assert alice.get(f"/api/v1/jobs/{job_id}").status_code == 200

    # Re-analyze after adding the missing skill closes that gap.
    _manual_skill(alice, "Kubernetes")
    refreshed = alice.post(f"/api/v1/jobs/{job_id}/analyze")
    assert refreshed.status_code == 200, refreshed.text
    refreshed_analysis = refreshed.json()["job"]["analysis"]
    assert "Kubernetes" in {item["label"] for item in refreshed_analysis["matched"]}
    assert "Kubernetes" not in {item["label"] for item in refreshed_analysis["gaps"]}
    assert refreshed_analysis["matched_count"] > analysis["matched_count"]

    assert sql_claim_id  # referenced claim exists from setup
    deleted = alice.delete(f"/api/v1/jobs/{job_id}")
    assert deleted.status_code == 200
    assert alice.get(f"/api/v1/jobs/{job_id}").status_code == 404
    with Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(JobDescription)) == 0
        actions = set(session.scalars(select(AuditEvent.action)).all())
    assert {"job.created", "job.reanalyzed", "job.deleted"} <= actions


def test_job_description_validation_and_whitespace_rejection(app):
    client = TestClient(app)
    _register(client, "validation4@example.test")
    assert client.post("/api/v1/jobs", json={"text": ""}).status_code == 422
    whitespace = client.post("/api/v1/jobs", json={"text": "   \n\t  "})
    assert whitespace.status_code == 422
    assert whitespace.json()["detail"]["code"] == "INVALID_JOB_DESCRIPTION"
    missing = client.get(f"/api/v1/jobs/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "JOB_NOT_FOUND"
    assert client.get("/api/v1/jobs").status_code == 200