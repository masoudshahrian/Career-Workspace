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

from helpers import make_docx, p_text
from persistence.config import Settings, normalize_database_url
from persistence.models import AuditEvent, JobApplication, JobDescription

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
        json={
            "title": "Backend Engineer",
            "company": "Example Corp",
            "location": "Remote",
            "source": "remotive",
            "source_url": "https://example.test/jobs/backend",
            "text": jd_text,
        },
    )
    assert created.status_code == 201, created.text
    job = created.json()["job"]
    job_id = job["id"]
    assert job["location"] == "Remote"
    assert job["source"] == "remotive"
    assert job["source_url"] == "https://example.test/jobs/backend"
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
    assert listed.json()["jobs"][0]["location"] == "Remote"
    assert listed.json()["jobs"][0]["source"] == "remotive"
    assert listed.json()["jobs"][0]["source_url"] == "https://example.test/jobs/backend"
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
    bad_url = client.post(
        "/api/v1/jobs",
        json={"text": "Python role", "source_url": "javascript:alert(1)"},
    )
    assert bad_url.status_code == 422
    assert bad_url.json()["detail"]["code"] == "INVALID_JOB_DESCRIPTION"
    missing = client.get(f"/api/v1/jobs/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "JOB_NOT_FOUND"
    assert client.get("/api/v1/jobs").status_code == 200


def test_job_search_endpoint_uses_reviewed_profile(app, monkeypatch):
    import api.main as api_main

    client = TestClient(app)
    _register(client, "jobsearch@example.test")
    skill = _manual_skill(client, "Python")
    captured = {}

    def fake_search(job_title, profile_data, **kwargs):
        captured["job_title"] = job_title
        captured["skills"] = {row["name"] for row in profile_data["skills"]}
        return {
            "query": {"job_title": job_title, "location": None, "profile_keywords": ["python"]},
            "providers_used": ["fake"],
            "warnings": [],
            "total_found": 1,
            "results": [
                {
                    "source": "fake",
                    "external_id": "1",
                    "title": "Backend Engineer",
                    "company": "Example Co",
                    "location": "Remote",
                    "remote": True,
                    "url": "https://example.test/job1",
                    "tags": ["Python"],
                    "published_at": None,
                    "snippet": "Python backend role",
                    "match": {
                        "matched_terms": ["Python"],
                        "gap_terms": [],
                        "matched_count": 1,
                        "gap_count": 0,
                        "coverage_percent": 100.0,
                    },
                }
            ],
            "profile_row_version": profile_data["profile"]["row_version"],
            "pending_claims": profile_data["pending_claims"],
        }

    monkeypatch.setattr(api_main, "search_web_jobs", fake_search)
    response = client.post(
        "/api/v1/jobs/search",
        json={"job_title": "Backend Engineer", "location": "Remote", "limit": 10},
    )
    assert response.status_code == 200, response.text
    assert captured["job_title"] == "Backend Engineer"
    assert "Python" in captured["skills"]
    assert response.json()["results"][0]["match"]["matched_terms"] == ["Python"]
    assert skill  # manual claim exists
    assert client.post("/api/v1/jobs/search", json={"job_title": "  "}).status_code == 422


def test_auto_job_search_endpoint_uses_reviewed_profile_queries(app, monkeypatch):
    import api.main as api_main

    client = TestClient(app)
    _register(client, "jobautosearch@example.test")

    # No reviewed profile data yet -> clear 422 before any external call.
    not_ready = client.post("/api/v1/jobs/search-auto", json={})
    assert not_ready.status_code == 422
    assert not_ready.json()["detail"]["code"] == "PROFILE_NOT_READY"

    _manual_skill(client, "Python")
    headline = client.post(
        "/api/v1/profile/claims",
        json={"field_path": "profile.headline", "normalized_value": {"value": "Backend Engineer"}},
    )
    assert headline.status_code == 201, headline.text
    from jobsearch import profile_queries

    captured = {}

    def fake_search_for_profile(profile_data, **kwargs):
        captured["queries"] = profile_queries(profile_data)
        captured["skills"] = {row["name"] for row in profile_data["skills"]}
        return {
            "queries": captured["queries"],
            "query": {"job_title": captured["queries"][0], "location": None, "profile_keywords": ["python"]},
            "providers_used": ["fake"],
            "warnings": [],
            "total_found": 1,
            "results": [
                {
                    "source": "fake",
                    "external_id": "auto-1",
                    "title": "Backend Engineer",
                    "company": "Example Co",
                    "location": "Remote",
                    "remote": True,
                    "url": "https://example.test/auto1",
                    "tags": ["Python"],
                    "published_at": None,
                    "snippet": "Python backend role",
                    "description": "Python backend role with APIs.",
                    "match": {
                        "matched_terms": ["Python"],
                        "gap_terms": [],
                        "matched_count": 1,
                        "gap_count": 0,
                        "coverage_percent": 100.0,
                    },
                }
            ],
            "profile_row_version": profile_data["profile"]["row_version"],
            "pending_claims": profile_data["pending_claims"],
        }

    monkeypatch.setattr(api_main, "search_web_jobs_for_profile", fake_search_for_profile)
    response = client.post("/api/v1/jobs/search-auto", json={"limit": 5})
    assert response.status_code == 200, response.text
    body = response.json()
    assert captured["queries"] == ["Backend Engineer", "Python"]
    assert captured["skills"] == {"Python"}
    assert body["queries"] == ["Backend Engineer", "Python"]
    assert body["results"][0]["description"] == "Python backend role with APIs."


def test_job_description_file_upload_txt_and_docx(app, tmp_path: Path):
    client = TestClient(app)
    _register(client, "upload4@example.test")
    _manual_skill(client, "Python")

    txt_response = client.post(
        "/api/v1/jobs/upload",
        files={
            "file": (
                "jd.txt",
                b"Requirements:\n- Python\n- Kubernetes\n",
                "text/plain",
            )
        },
        data={"title": "Platform Engineer", "company": "Example Corp"},
    )
    assert txt_response.status_code == 201, txt_response.text
    txt_job = txt_response.json()["job"]
    assert txt_job["title"] == "Platform Engineer"
    assert "Requirements" in txt_job["raw_text"]
    assert txt_job["analysis"]["matched_count"] >= 1
    assert "Kubernetes" in {gap["label"] for gap in txt_job["analysis"]["gaps"]}

    docx_path = make_docx(
        tmp_path / "jd.docx",
        p_text("Requirements:") + p_text("Docker") + p_text("Terraform"),
    )
    docx_response = client.post(
        "/api/v1/jobs/upload",
        files={
            "file": (
                "jd.docx",
                docx_path.read_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"title": "DevOps Engineer"},
    )
    assert docx_response.status_code == 201, docx_response.text
    docx_job = docx_response.json()["job"]
    assert "Docker" in docx_job["raw_text"]
    assert docx_job["analysis"]["gap_count"] >= 1

    bad_extension = client.post(
        "/api/v1/jobs/upload",
        files={"file": ("jd.exe", b"MZ-not-allowed", "application/octet-stream")},
    )
    assert bad_extension.status_code == 415
    empty = client.post(
        "/api/v1/jobs/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty.status_code == 400
    assert empty.json()["detail"]["code"] == "EMPTY_FILE"


def test_application_tracker_and_grounded_cover_letter(app):
    alice = TestClient(app)
    bob = TestClient(app)
    _register(alice, "tracker@example.test")
    _register(bob, "tracker-bob@example.test")

    name_claim = alice.post(
        "/api/v1/profile/claims",
        json={"field_path": "contact.full_name", "normalized_value": {"value": "Jane Example"}},
    )
    assert name_claim.status_code == 201
    python_claim = _manual_skill(alice, "Python")
    docker_claim = _manual_skill(alice, "Docker")
    experience = alice.post(
        "/api/v1/profile/claims",
        json={
            "field_path": "experience.entry",
            "normalized_value": {
                "title": "Software Engineer",
                "company": "Example Co",
                "description": "Built Python services with Docker.",
                "start_year": 2020,
                "end_year": 2022,
                "date_precision": "year",
            },
        },
    )
    assert experience.status_code == 201, experience.text

    job = alice.post(
        "/api/v1/jobs",
        json={
            "title": "Backend Engineer",
            "company": "Example Corp",
            "text": "Requirements:\n- Python\n- Docker\n- Kubernetes\n",
        },
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["job"]["id"]

    created = alice.post(
        "/api/v1/applications",
        json={
            "job_description_id": job_id,
            "status": "applied",
            "applied_at": "2026-12-20",
            "notes": "Referred by a friend",
        },
    )
    assert created.status_code == 201, created.text
    application = created.json()["application"]
    app_id = application["id"]
    assert application["title"] == "Backend Engineer"
    assert application["company"] == "Example Corp"
    assert application["status"] == "applied"
    assert application["applied_at"] == "2026-12-20"
    assert application["cover_letter"] is None

    listed = alice.get("/api/v1/applications")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["applications"]] == [app_id]

    # Cross-user isolation.
    assert bob.get("/api/v1/applications").json()["applications"] == []
    assert bob.get(f"/api/v1/applications/{app_id}").status_code == 404
    assert bob.patch(
        f"/api/v1/applications/{app_id}", json={"status": "offer"}
    ).status_code == 404
    assert bob.post(f"/api/v1/applications/{app_id}/cover-letter").status_code == 404
    assert bob.delete(f"/api/v1/applications/{app_id}").status_code == 404

    updated = alice.patch(
        f"/api/v1/applications/{app_id}", json={"status": "interviewing"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["application"]["status"] == "interviewing"
    bad_status = alice.patch(
        f"/api/v1/applications/{app_id}", json={"status": "ghosted"}
    )
    assert bad_status.status_code == 422
    assert bad_status.json()["detail"]["code"] == "INVALID_APPLICATION_STATUS"

    letter = alice.post(f"/api/v1/applications/{app_id}/cover-letter")
    assert letter.status_code == 200, letter.text
    detail = letter.json()["application"]
    content = detail["cover_letter"]
    assert content and "Backend Engineer" in content and "Example Corp" in content
    assert "Python" in content and "Docker" in content
    assert "Kubernetes" not in content
    assert "Jane Example" in content
    evidence = detail["cover_letter_evidence"]
    used_claim_ids = {item["claim_id"] for item in evidence["citations"]}
    assert {python_claim, docker_claim} & used_claim_ids
    assert "Kubernetes" in evidence["gap_terms"]
    assert evidence["pending_claims"] == 0

    # A second generation is deterministic and the letter is persisted.
    again = alice.post(f"/api/v1/applications/{app_id}/cover-letter")
    assert again.status_code == 200
    assert again.json()["application"]["cover_letter"] == content

    # Applications without a linked job cannot generate a cover letter.
    standalone = alice.post(
        "/api/v1/applications",
        json={"title": "Standalone role", "company": "Example Org", "status": "saved"},
    )
    assert standalone.status_code == 201, standalone.text
    standalone_id = standalone.json()["application"]["id"]
    assert alice.post(
        f"/api/v1/applications/{standalone_id}/cover-letter"
    ).status_code == 409

    deleted = alice.delete(f"/api/v1/applications/{app_id}")
    assert deleted.status_code == 200
    assert alice.get(f"/api/v1/applications/{app_id}").status_code == 404
    assert alice.delete(f"/api/v1/applications/{standalone_id}").status_code == 200
    with Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(JobApplication)) == 0
        actions = set(session.scalars(select(AuditEvent.action)).all())
    assert {
        "application.created",
        "application.updated",
        "application.cover_letter_generated",
        "application.deleted",
    } <= actions