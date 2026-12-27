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
from persistence.models import (
    AuditEvent,
    CandidateProfile,
    Certification,
    Education,
    Experience,
    Link,
    ProfileClaim,
    ProfileFieldClaim,
    Project,
    Skill,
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
        queue_prefix=f"careerpilot-test3-{uuid.uuid4().hex}",
        max_upload_bytes=2_000_000,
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


def _synthetic_cv_docx(tmp_path: Path) -> bytes:
    lines = [
        "Jane Example",
        "Software Engineer",
        "jane@example.test | +1 555 010 1234",
        "Location: Tehran, Iran",
        "Summary",
        "Engineer building reliable document systems.",
        "Experience",
        "Software Engineer | Example Co | Jan 2020 - Present",
        "Built review workflows.",
        "Education",
        "B.Sc. in Computer Science | Example University | 2014 - 2018",
        "Skills",
        "Languages: Python, SQL",
        "Certifications",
        "Example Certified Engineer - Example Org - Mar 2023",
    ]
    body = "".join(p_text(line) for line in lines)
    path = make_docx(tmp_path / f"{uuid.uuid4().hex}.docx", body)
    return path.read_bytes()


def _upload_docx(client: TestClient, data: bytes, *, filename: str = "cv.docx"):
    return client.post(
        "/api/v1/documents",
        files={
            "file": (
                filename,
                data,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"document_type": "cv"},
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


def test_default_asgi_app_is_module_level() -> None:
    pytest.importorskip("fastapi")
    from api.main import app as asgi_app

    assert asgi_app.title == "CareerPilot API"


def _claims_by_path(claims: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for claim in claims:
        grouped.setdefault(claim["field_path"], []).append(claim)
    return grouped


def _processed_document(client: TestClient, settings: Settings, tmp_path: Path) -> tuple[str, list[dict]]:
    pdf_bytes = _synthetic_cv_docx(tmp_path)
    upload = _upload_docx(client, pdf_bytes)
    assert upload.status_code == 201, upload.text
    document_id = upload.json()["id"]
    _run_worker_once(settings)
    status = client.get(f"/api/v1/documents/{document_id}/status")
    assert status.status_code == 200, status.text
    status_body = status.json()
    assert status_body["status"] == "processed", status_body
    assert status_body["latest_run"]["metrics"]["claims_proposed"] > 0
    return document_id, status_body


def test_extraction_review_queue_pending_excluded_from_profile(app, settings, tmp_path):
    client = TestClient(app)
    _register(client, "reviewer@example.test")
    document_id, status_body = _processed_document(client, settings, tmp_path)

    queue = client.get("/api/v1/claims")
    assert queue.status_code == 200, queue.text
    body = queue.json()
    claims = body["claims"]
    assert claims and all(claim["review_status"] == "pending" for claim in claims)
    assert body["counts"]["pending"] == len(claims)
    assert body["counts"]["accepted"] == 0
    grouped = _claims_by_path(claims)

    assert grouped["contact.full_name"][0]["normalized_value"] == {"value": "Jane Example"}
    assert grouped["contact.email"][0]["normalized_value"] == {"value": "jane@example.test"}
    assert grouped["contact.phone"][0]["normalized_value"] == {"value": "+1 555 010 1234"}
    assert grouped["contact.location"][0]["normalized_value"] == {"value": "Tehran, Iran"}
    assert grouped["profile.headline"][0]["normalized_value"] == {"value": "Software Engineer"}

    experience = grouped["experience.entry"][0]
    assert experience["normalized_value"]["company"] == "Example Co"
    assert experience["normalized_value"]["title"] == "Software Engineer"
    assert experience["normalized_value"]["start_year"] == 2020
    assert experience["normalized_value"]["start_month"] == 1
    assert experience["normalized_value"]["is_current"] is True
    assert experience["normalized_value"]["date_precision"] == "month"
    assert "Built review workflows." in experience["normalized_value"]["description"]
    assert experience["evidence"]["page_number"] == 1
    assert "Software Engineer | Example Co" in experience["evidence"]["text"]
    assert experience["method"] == "deterministic_rule"
    assert experience["extractor_version"] == "careerpilot-cv-rules-v2"

    education = grouped["education.entry"][0]["normalized_value"]
    assert education["institution"] == "Example University"
    assert education["degree"] == "B.Sc."
    assert education["field_of_study"] == "Computer Science"
    assert (education["start_year"], education["end_year"]) == (2014, 2018)

    skills = {claim["normalized_value"]["name"] for claim in grouped["skill.entry"]}
    assert skills == {"Python", "SQL"}
    assert grouped["certification.entry"][0]["normalized_value"]["name"] == "Example Certified Engineer"
    assert grouped["certification.entry"][0]["normalized_value"]["issuer"] == "Example Org"

    # Filters work for status, section, and document.
    assert client.get("/api/v1/claims?status=accepted").json()["claims"] == []
    assert len(client.get("/api/v1/claims?section=skill").json()["claims"]) == 2
    scoped = client.get(f"/api/v1/claims?document_id={document_id}").json()["claims"]
    assert len(scoped) == len(claims)
    assert client.get("/api/v1/claims?status=bogus").status_code == 422
    assert client.get("/api/v1/claims?section=bogus").status_code == 422

    # Pending claims must not leak into the canonical profile.
    profile = client.get("/api/v1/profile")
    assert profile.status_code == 200, profile.text
    profile_body = profile.json()
    assert profile_body["profile"]["full_name"] is None
    assert profile_body["experiences"] == []
    assert profile_body["educations"] == []
    assert profile_body["skills"] == []
    assert profile_body["pending_claims"] == len(claims)
    assert len(profile_body["field_sources"]) == 0

    # Cross-user access is isolated.
    bob = TestClient(app)
    _register(bob, "bob@example.test")
    assert bob.get("/api/v1/claims").json()["claims"] == []
    assert bob.get("/api/v1/profile").json()["profile"]["full_name"] is None
    claim_id = claims[0]["id"]
    assert bob.get(f"/api/v1/claims/{claim_id}").status_code == 404
    assert bob.post(f"/api/v1/claims/{claim_id}/accept").status_code == 404
    assert bob.post(f"/api/v1/claims/{claim_id}/edit", json={"normalized_value": {"value": "Bob"}}).status_code == 404
    assert bob.post(f"/api/v1/claims/{claim_id}/reject").status_code == 404
    assert bob.post(f"/api/v1/claims/{claim_id}/reset").status_code == 404
    assert bob.delete(f"/api/v1/documents/{document_id}").status_code == 404
    assert client.get(f"/api/v1/claims/{claim_id}").status_code == 200

    # The synthetic CV marker never leaks into audit rows.
    with Session(app.state.engine) as session:
        audit_rows = session.scalars(select(AuditEvent)).all()
        assert any(row.action == "claims.proposed" for row in audit_rows)
        assert all(
            "Built review workflows" not in str(row.before_state) + str(row.after_state)
            for row in audit_rows
        )
        assert "Software Engineer | Example Co" not in (status_body["latest_run"]["metrics"].get("warnings") or [])


def test_accept_edit_reject_reset_manual_and_canonical_provenance(app, settings, tmp_path):
    client = TestClient(app)
    _register(client, "canonical@example.test")
    _processed_document(client, settings, tmp_path)
    claims = client.get("/api/v1/claims?limit=200").json()["claims"]
    grouped = _claims_by_path(claims)

    name_claim = grouped["contact.full_name"][0]
    accepted = client.post(f"/api/v1/claims/{name_claim['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["claim"]["review_status"] == "accepted"
    assert accepted.json()["claim"]["reviewed_at"] is not None

    profile = client.get("/api/v1/profile").json()
    assert profile["profile"]["full_name"] == "Jane Example"
    assert profile["field_sources"]["contact.full_name"] == name_claim["id"]
    assert profile["pending_claims"] == len(claims) - 1

    # Accept with changed value becomes edited.
    email_claim = grouped["contact.email"][0]
    email_accepted = client.post(
        f"/api/v1/claims/{email_claim['id']}/accept",
        json={"normalized_value": {"value": "jane.alt@example.test"}},
    )
    assert email_accepted.status_code == 200, email_accepted.text
    assert email_accepted.json()["claim"]["review_status"] == "edited"
    assert client.get("/api/v1/profile").json()["profile"]["email"] == "jane.alt@example.test"

    # Edit an experience claim; canonical row mirrors the edit and keeps provenance.
    experience_claim = grouped["experience.entry"][0]
    original = dict(experience_claim["normalized_value"])
    original["company"] = "Edited Co"
    edited = client.post(
        f"/api/v1/claims/{experience_claim['id']}/edit",
        json={"normalized_value": original},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["claim"]["review_status"] == "edited"
    profile = client.get("/api/v1/profile").json()
    assert len(profile["experiences"]) == 1
    row = profile["experiences"][0]
    assert row["company"] == "Edited Co"
    assert row["title"] == "Software Engineer"
    assert row["claim_id"] == experience_claim["id"]
    assert row["is_manual"] is False
    assert "day" not in row

    # Invalid edits are rejected without changing canonical data.
    bad_edit = client.post(
        f"/api/v1/claims/{experience_claim['id']}/edit",
        json={"normalized_value": {"company": "X", "start_year": 2020, "start_month": 99}},
    )
    assert bad_edit.status_code == 422
    assert bad_edit.json()["detail"]["code"] == "INVALID_CLAIM_VALUE"
    assert client.get(f"/api/v1/claims/{experience_claim['id']}").json()["claim"]["normalized_value"]["company"] == "Edited Co"

    # Invalid value for a known field is refused.
    bad_value = client.post(
        "/api/v1/claims/" + name_claim["id"] + "/edit",
        json={"normalized_value": {"value": ""}},
    )
    assert bad_value.status_code == 422
    assert bad_value.json()["detail"]["code"] == "INVALID_CLAIM_VALUE"

    # Reject removes the canonical projection; pending/rejected stay out.
    rejected = client.post(f"/api/v1/claims/{experience_claim['id']}/reject")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["claim"]["review_status"] == "rejected"
    profile = client.get("/api/v1/profile").json()
    assert profile["experiences"] == []
    assert client.post(
        f"/api/v1/claims/{experience_claim['id']}/accept"
    ).status_code == 409
    reset = client.post(f"/api/v1/claims/{experience_claim['id']}/reset")
    assert reset.status_code == 200
    assert reset.json()["claim"]["review_status"] == "pending"
    assert client.get("/api/v1/profile").json()["experiences"] == []
    re_accepted = client.post(f"/api/v1/claims/{experience_claim['id']}/accept")
    assert re_accepted.status_code == 200
    assert client.get("/api/v1/profile").json()["experiences"][0]["company"] == "Edited Co"

    # Rejecting an accepted scalar clears the canonical scalar.
    rejected_name = client.post(f"/api/v1/claims/{name_claim['id']}/reject")
    assert rejected_name.status_code == 200
    assert client.get("/api/v1/profile").json()["profile"]["full_name"] is None

    # Manual scalar entry works and is marked manual provenance.
    manual_name = client.post(
        "/api/v1/profile/claims",
        json={"field_path": "contact.full_name", "normalized_value": {"value": "Manual Name"}},
    )
    assert manual_name.status_code == 201, manual_name.text
    manual_body = manual_name.json()["claim"]
    assert manual_body["review_status"] == "accepted"
    assert manual_body["method"] == "manual"
    assert manual_body["evidence"] is None
    assert client.get("/api/v1/profile").json()["profile"]["full_name"] == "Manual Name"

    # Manual section entry appears in canonical profile marked manual.
    manual_skill = client.post(
        "/api/v1/profile/claims",
        json={
            "field_path": "skill.entry",
            "normalized_value": {"name": "Docker", "normalized_name": None, "category": "Cloud"},
            "raw_value": "manual note",
        },
    )
    assert manual_skill.status_code == 201, manual_skill.text
    manual_skill_body = manual_skill.json()["claim"]
    assert manual_skill_body["method"] == "manual"
    assert manual_skill_body["normalized_value"]["normalized_name"] == "docker"
    profile = client.get("/api/v1/profile").json()
    manual_rows = [row for row in profile["skills"] if row["is_manual"]]
    assert len(manual_rows) == 1 and manual_rows[0]["name"] == "Docker"
    assert manual_rows[0]["claim_id"] == manual_skill_body["id"]

    # Invalid manual claims are refused.
    assert client.post(
        "/api/v1/profile/claims",
        json={"field_path": "contact.email", "normalized_value": {"value": "bad"}},
    ).status_code == 422
    assert client.post(
        "/api/v1/profile/claims",
        json={"field_path": "unknown.field", "normalized_value": {"value": "x"}},
    ).status_code == 422

    # Canonical totals traced to claims.
    with Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(ProfileClaim)) >= len(claims)
        assert session.scalar(select(func.count()).select_from(Skill)) == 1
        assert session.scalar(select(func.count()).select_from(Experience)) == 1
        assert session.scalar(select(func.count()).select_from(CandidateProfile)) == 1
        assert session.scalar(select(func.count()).select_from(ProfileFieldClaim)) == 2
        audit_actions = set(session.scalars(select(AuditEvent.action)).all())
    assert {
        "claim.accepted",
        "claim.edited",
        "claim.rejected",
        "claim.reset",
        "claim.manual_added",
    } <= audit_actions


def test_scalar_claim_supersede_semantics(app, settings, tmp_path):
    client = TestClient(app)
    _register(client, "supersede@example.test")
    _processed_document(client, settings, tmp_path)
    claims = client.get("/api/v1/claims?limit=200").json()["claims"]
    first = _claims_by_path(claims)["contact.full_name"][0]

    accepted = client.post(f"/api/v1/claims/{first['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    profile = client.get("/api/v1/profile").json()
    assert profile["profile"]["full_name"] == "Jane Example"
    assert profile["field_sources"]["contact.full_name"] == first["id"]

    manual = client.post(
        "/api/v1/profile/claims",
        json={"field_path": "contact.full_name", "normalized_value": {"value": "New Name"}},
    )
    assert manual.status_code == 201, manual.text
    manual_id = manual.json()["claim"]["id"]
    assert client.get(f"/api/v1/claims/{first['id']}").json()["claim"]["review_status"] == "superseded"
    profile = client.get("/api/v1/profile").json()
    assert profile["profile"]["full_name"] == "New Name"
    assert profile["field_sources"]["contact.full_name"] == manual_id
    counts = client.get("/api/v1/claims?status=all").json()["counts"]
    assert counts["superseded"] == 1
    superseded = client.get("/api/v1/claims?status=superseded").json()["claims"]
    assert [claim["id"] for claim in superseded] == [first["id"]]

    # Re-accepting the superseded claim makes it canonical and supersedes the manual one.
    re_accepted = client.post(f"/api/v1/claims/{first['id']}/accept")
    assert re_accepted.status_code == 200, re_accepted.text
    assert client.get(f"/api/v1/claims/{manual_id}").json()["claim"]["review_status"] == "superseded"
    profile = client.get("/api/v1/profile").json()
    assert profile["profile"]["full_name"] == "Jane Example"
    assert profile["field_sources"]["contact.full_name"] == first["id"]

    # Rejecting the canonical claim clears the field; superseded claims do not auto-revive.
    rejected = client.post(f"/api/v1/claims/{first['id']}/reject")
    assert rejected.status_code == 200, rejected.text
    profile = client.get("/api/v1/profile").json()
    assert profile["profile"]["full_name"] is None
    assert "contact.full_name" not in profile["field_sources"]

    # Reset and accept the previously superseded manual claim.
    assert client.post(f"/api/v1/claims/{manual_id}/reset").status_code == 200
    assert client.get(f"/api/v1/claims/{manual_id}").json()["claim"]["review_status"] == "pending"
    assert client.post(f"/api/v1/claims/{manual_id}/accept").status_code == 200
    profile = client.get("/api/v1/profile").json()
    assert profile["profile"]["full_name"] == "New Name"
    assert profile["field_sources"]["contact.full_name"] == manual_id
    with Session(app.state.engine) as session:
        actions = set(session.scalars(select(AuditEvent.action)).all())
    assert "claim.superseded" in actions


def test_accept_all_pending_claims_accepts_entire_queue_in_one_action(app, settings, tmp_path):
    client = TestClient(app)
    _register(client, "approveall@example.test")
    document_id, _status = _processed_document(client, settings, tmp_path)
    claims = client.get("/api/v1/claims?limit=200").json()["claims"]
    grouped = _claims_by_path(claims)
    assert len(grouped["skill.entry"]) == 2
    rejected_id = grouped["skill.entry"][0]["id"]
    pending_ids = {claim["id"] for claim in claims if claim["id"] != rejected_id}

    # A rejected claim is an explicit decision and must stay rejected.
    rejected = client.post(f"/api/v1/claims/{rejected_id}/reject")
    assert rejected.status_code == 200, rejected.text

    response = client.post("/api/v1/claims/accept-all")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted_count"] == len(pending_ids)
    assert {claim["id"] for claim in body["claims"]} == pending_ids
    assert all(claim["review_status"] == "accepted" for claim in body["claims"])
    assert body["counts"]["pending"] == 0
    assert body["counts"]["accepted"] == len(pending_ids)
    assert body["counts"]["rejected"] == 1

    profile = client.get("/api/v1/profile").json()
    assert profile["pending_claims"] == 0
    assert profile["profile"]["full_name"] == "Jane Example"
    assert len(profile["experiences"]) == 1
    assert len(profile["educations"]) == 1
    assert len(profile["certifications"]) == 1
    assert len(profile["skills"]) == 1
    assert profile["field_sources"]["contact.full_name"]

    # Empty queue is a safe no-op.
    again = client.post("/api/v1/claims/accept-all")
    assert again.status_code == 200, again.text
    assert again.json()["accepted_count"] == 0

    # Optional scoping by document/section still validates input.
    bad_section = client.post("/api/v1/claims/accept-all?section=unknown")
    assert bad_section.status_code == 422
    assert bad_section.json()["detail"]["code"] == "INVALID_SECTION"

    # Scoped approval on a second document accepts only that document's claims.
    second_document_id, _status = _processed_document(client, settings, tmp_path)
    second_claims = client.get(
        f"/api/v1/claims?document_id={second_document_id}&limit=200"
    ).json()["claims"]
    assert len(second_claims) > 0 and all(c["review_status"] == "pending" for c in second_claims)
    scoped = client.post(f"/api/v1/claims/accept-all?document_id={second_document_id}")
    assert scoped.status_code == 200, scoped.text
    assert scoped.json()["accepted_count"] == len(second_claims)
    assert scoped.json()["counts"]["pending"] == 0

    with Session(app.state.engine) as session:
        actions = set(session.scalars(select(AuditEvent.action)).all())
    assert "claim.accepted" in actions


def test_document_delete_removes_claims_and_document_derived_canonical_data(app, settings, tmp_path):
    client = TestClient(app)
    _register(client, "cleanup@example.test")
    document_id, _status = _processed_document(client, settings, tmp_path)
    claims = client.get("/api/v1/claims?limit=200").json()["claims"]
    grouped = _claims_by_path(claims)
    for path in ("contact.full_name", "experience.entry", "education.entry", "skill.entry"):
        for claim in grouped[path]:
            response = client.post(f"/api/v1/claims/{claim['id']}/accept")
            assert response.status_code == 200, response.text

    manual_skill = client.post(
        "/api/v1/profile/claims",
        json={"field_path": "skill.entry", "normalized_value": {"name": "Manual Skill"}},
    )
    assert manual_skill.status_code == 201
    profile_before = client.get("/api/v1/profile").json()
    assert profile_before["profile"]["full_name"] == "Jane Example"
    assert len(profile_before["experiences"]) == 1
    assert len(profile_before["skills"]) == 3  # 2 document skills + 1 manual

    deleted = client.delete(f"/api/v1/documents/{document_id}")
    assert deleted.status_code == 200, deleted.text
    profile_after = client.get("/api/v1/profile").json()
    assert profile_after["profile"]["full_name"] is None
    assert profile_after["experiences"] == []
    assert profile_after["educations"] == []
    # Only the manual skill survives; document-sourced data disappeared.
    assert [row["name"] for row in profile_after["skills"]] == ["Manual Skill"]
    assert profile_after["skills"][0]["is_manual"] is True
    with Session(app.state.engine) as session:
        assert session.scalar(select(func.count()).select_from(ProfileClaim)) == 1
        assert session.scalar(select(func.count()).select_from(Experience)) == 0
        assert session.scalar(select(func.count()).select_from(Education)) == 0
        assert session.scalar(select(func.count()).select_from(Certification)) == 0
        assert session.scalar(select(func.count()).select_from(Project)) == 0
        assert session.scalar(select(func.count()).select_from(Link)) == 0
        remaining = session.scalars(select(ProfileClaim)).all()
        assert [claim.method for claim in remaining] == ["manual"]