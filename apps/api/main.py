"""FastAPI application for CareerPilot Phase 3 review workflow."""

from __future__ import annotations

import logging
import tempfile
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import redis
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ingestion.queue import RedisJobQueue
from ingestion.storage import (
    EmptyUpload,
    LocalObjectStorage,
    StorageError,
    UploadTooLarge,
)
from ingestion.validation import (
    UploadValidationError,
    validate_content,
    validate_document_type,
    validate_metadata,
)
from extraction import ClaimValidationError
from ocr_adapter import DefaultDocumentProcessor, DocumentType, PIPELINE_VERSION, ResultStatus
from persistence.auth import (
    add_audit_event,
    authenticate_user,
    create_session,
    register_user,
    resolve_session_user,
    revoke_session,
)
from persistence.config import Settings
from persistence.db import make_engine, make_session_factory
from persistence.models import Document, ProcessingRun, User
from persistence.repository import (
    document_detail,
    document_summary,
    find_duplicate_document,
    get_or_create_profile,
    get_owned_document,
    list_owned_documents,
)
from persistence.account import delete_account, export_account_data
from persistence.security import verify_password
from jobsearch import search_web_jobs, search_web_jobs_for_profile
from persistence.jobs import (
    create_job as create_job_record,
    delete_job_record,
    get_owned_job,
    job_detail,
    job_summary,
    list_owned_jobs,
    refresh_job,
)
from persistence.applications import (
    ApplicationError,
    application_detail,
    application_summary,
    create_application,
    delete_application_record,
    generate_application_cover_letter,
    get_owned_application,
    list_owned_applications,
    update_application,
)
from persistence.review import (
    ClaimReviewError,
    accept_claim,
    accept_pending_claims,
    add_manual_claim,
    claim_dict,
    claim_queue_counts,
    edit_claim,
    get_owned_claim,
    list_owned_claims,
    profile_dict,
    reject_claim,
    remove_document_claims,
    reset_claim,
)

logger = logging.getLogger(__name__)

SESSION_COOKIE = "careerpilot_session"


def api_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=1024)
    display_name: str | None = Field(default=None, max_length=200)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class ClaimEditRequest(BaseModel):
    normalized_value: Any = None


class ManualClaimRequest(BaseModel):
    field_path: str = Field(min_length=3, max_length=255)
    normalized_value: Any
    raw_value: str | None = Field(default=None, max_length=4000)


class JobDescriptionRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    source: str | None = Field(default=None, max_length=64)
    source_url: str | None = Field(default=None, max_length=2048)
    text: str = Field(min_length=1, max_length=100_000)


class ApplicationCreateRequest(BaseModel):
    job_description_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, max_length=32)
    applied_at: date | None = None
    notes: str | None = Field(default=None, max_length=5000)


class ApplicationUpdateRequest(BaseModel):
    status: str | None = Field(default=None, max_length=32)
    title: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    applied_at: date | None = None
    notes: str | None = Field(default=None, max_length=5000)


class AccountDeleteRequest(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class JobSearchRequest(BaseModel):
    job_title: str = Field(min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=20, ge=1, le=50)


class JobAutoSearchRequest(BaseModel):
    location: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=20, ge=1, le=50)


def _user_public(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "display_name": user.display_name,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def _set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=max(1, settings.session_ttl_hours) * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    runtime_settings = settings or Settings.from_env()
    app = FastAPI(title="CareerPilot API", version="0.4.0")
    engine = make_engine(runtime_settings.database_url)
    session_factory = make_session_factory(engine)
    app.state.settings = runtime_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.storage = LocalObjectStorage(runtime_settings.storage_dir)
    app.state.queue = RedisJobQueue.from_url(
        runtime_settings.redis_url, prefix=runtime_settings.queue_prefix
    )

    def get_db(request: Request):
        session = request.app.state.session_factory()
        try:
            yield session
        finally:
            session.close()

    def get_current_user(
        request: Request, db: Session = Depends(get_db)
    ) -> User:
        token = request.cookies.get(SESSION_COOKIE)
        user = resolve_session_user(db, token)
        if user is None:
            raise api_error(401, "AUTH_REQUIRED", "Authentication required")
        return user

    def enforce_rate_limit(request: Request, scope: str, limit: int, window_seconds: int = 60) -> None:
        if limit <= 0:
            return
        client_host = request.client.host if request.client else "unknown"
        try:
            count = request.app.state.queue.rate_limit_hit(
                f"{scope}:{client_host}", window_seconds=window_seconds
            )
        except redis.RedisError:
            return
        if count is not None and count > limit:
            raise api_error(
                429,
                "RATE_LIMITED",
                "Too many requests; please try again later",
            )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path == "/":
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:",
            )
        return response

    @app.get("/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": "api",
            "pipeline_version": PIPELINE_VERSION,
            "phase": "phase-4-product-workflow",
        }

    @app.get("/ready")
    def ready(request: Request, db: Session = Depends(get_db)) -> dict:
        db.execute(text("SELECT 1"))
        redis_ok = False
        try:
            redis_ok = request.app.state.queue.ping()
        except redis.RedisError:
            redis_ok = False
        if not redis_ok:
            raise api_error(503, "DEPENDENCY_UNAVAILABLE", "Redis is not ready")
        return {"status": "ready", "database": True, "redis": True}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _INDEX_HTML

    @app.post("/api/v1/auth/register")
    def register(
        payload: RegisterRequest,
        request: Request,
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        settings_obj: Settings = request.app.state.settings
        enforce_rate_limit(
            request, "auth:register", settings_obj.auth_rate_limit_per_minute
        )
        if not settings_obj.allow_registration:
            raise api_error(403, "REGISTRATION_DISABLED", "Registration is disabled")
        try:
            user = register_user(
                db,
                email=payload.email,
                password=payload.password,
                display_name=payload.display_name,
            )
        except ValueError as exc:
            if str(exc) == "EMAIL_TAKEN":
                raise api_error(409, "EMAIL_TAKEN", "Email is already registered") from exc
            raise api_error(422, "INVALID_INPUT", str(exc)) from exc
        token = create_session(db, user, ttl_hours=settings_obj.session_ttl_hours)
        db.commit()
        response = JSONResponse({"user": _user_public(user)}, status_code=201)
        _set_session_cookie(response, token, settings_obj)
        return response

    @app.post("/api/v1/auth/login")
    def login(
        payload: LoginRequest,
        request: Request,
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        settings_obj: Settings = request.app.state.settings
        enforce_rate_limit(
            request, "auth:login", settings_obj.auth_rate_limit_per_minute
        )
        user = authenticate_user(db, email=payload.email, password=payload.password)
        if user is None:
            raise api_error(401, "INVALID_CREDENTIALS", "Invalid email or password")
        token = create_session(db, user, ttl_hours=settings_obj.session_ttl_hours)
        add_audit_event(
            db,
            user_id=user.id,
            actor="user",
            entity_type="user",
            entity_id=user.id,
            action="user.logged_in",
            after_state={"user_id": str(user.id)},
        )
        db.commit()
        response = JSONResponse({"user": _user_public(user)})
        _set_session_cookie(response, token, settings_obj)
        return response

    @app.post("/api/v1/auth/logout")
    def logout(
        request: Request,
        response: Response,
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        token = request.cookies.get(SESSION_COOKIE)
        user = resolve_session_user(db, token)
        if user is not None:
            revoke_session(db, token)
            add_audit_event(
                db,
                user_id=user.id,
                actor="user",
                entity_type="user",
                entity_id=user.id,
                action="user.logged_out",
                after_state={"user_id": str(user.id)},
            )
            db.commit()
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"status": "ok"}

    @app.get("/api/v1/auth/me")
    def me(user: User = Depends(get_current_user)) -> dict:
        return {"user": _user_public(user)}

    @app.get("/api/v1/account/export")
    def export_account(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        payload = export_account_data(db, user=user)
        return JSONResponse(
            payload,
            headers={
                "Content-Disposition": 'attachment; filename="careerpilot-account-export.json"'
            },
        )

    @app.post("/api/v1/account/delete")
    def delete_account_endpoint(
        payload: AccountDeleteRequest,
        request: Request,
        response: Response,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        if not user.password_hash or not verify_password(payload.password, user.password_hash):
            raise api_error(401, "INVALID_CREDENTIALS", "Invalid password")
        storage: LocalObjectStorage = request.app.state.storage
        user_id = str(user.id)
        try:
            storage_keys = delete_account(db, user=user)
            db.commit()
        except Exception:
            db.rollback()
            raise
        for key in storage_keys:
            try:
                storage.delete(key)
            except StorageError:
                logger.warning(
                    "account_storage_cleanup_failed",
                    extra={"user_id": user_id},
                )
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"status": "deleted"}

    @app.post("/api/v1/documents", status_code=201)
    def upload_document(
        request: Request,
        response: Response,
        file: UploadFile = File(...),
        document_type: str = Form("cv"),
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        settings_obj: Settings = request.app.state.settings
        if request.app.state.settings.upload_rate_limit_per_minute > 0:
            enforce_rate_limit(
                request,
                "upload:document",
                settings_obj.upload_rate_limit_per_minute,
            )
        storage: LocalObjectStorage = request.app.state.storage
        try:
            doc_type = validate_document_type(document_type)
            sanitized_name, extension, expected_mime = validate_metadata(
                file.filename, file.content_type
            )
        except UploadValidationError as exc:
            raise api_error(exc.status_code, exc.code, exc.message) from exc

        stored = None
        try:
            stored = storage.save_stream(
                file.file, extension=extension, max_bytes=settings_obj.max_upload_bytes
            )
            validate_content(stored.path, extension)
        except UploadValidationError as exc:
            if stored is not None:
                storage.delete(stored.storage_key)
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        except UploadTooLarge as exc:
            raise api_error(413, "FILE_TOO_LARGE", "Upload exceeds maximum allowed size") from exc
        except EmptyUpload as exc:
            raise api_error(400, "EMPTY_FILE", "Uploaded file is empty") from exc
        except StorageError as exc:
            if stored is not None:
                storage.delete(stored.storage_key)
            raise api_error(500, "STORAGE_ERROR", "Could not store upload") from exc
        except Exception:
            if stored is not None:
                storage.delete(stored.storage_key)
            raise
        finally:
            file.file.close()

        assert stored is not None
        try:
            profile = get_or_create_profile(db, user.id)
            document = Document(
                profile_id=profile.id,
                document_type=doc_type,
                original_filename=sanitized_name,
                storage_key=stored.storage_key,
                mime_type=expected_mime,
                size_bytes=stored.size_bytes,
                sha256=stored.sha256,
                status="uploaded",
            )
            db.add(document)
            db.flush()
            run = ProcessingRun(
                document_id=document.id,
                pipeline_version=PIPELINE_VERSION,
                status="queued",
                attempts=0,
                max_attempts=settings_obj.worker_max_attempts,
                queued_at=utcnow(),
            )
            db.add(run)
            db.flush()
            duplicate_id = find_duplicate_document(
                db,
                profile_id=profile.id,
                sha256=stored.sha256,
                exclude_document_id=document.id,
            )
            add_audit_event(
                db,
                user_id=user.id,
                actor="user",
                entity_type="document",
                entity_id=document.id,
                action="document.uploaded",
                after_state={
                    "document_id": str(document.id),
                    "document_type": doc_type,
                    "mime_type": expected_mime,
                    "size_bytes": stored.size_bytes,
                    "sha256": stored.sha256,
                    "status": "uploaded",
                    "processing_run_id": str(run.id),
                    "duplicate_of": str(duplicate_id) if duplicate_id else None,
                },
            )
            db.commit()
        except Exception:
            db.rollback()
            storage.delete(stored.storage_key)
            raise

        try:
            request.app.state.queue.enqueue(str(run.id))
        except redis.RedisError:
            logger.warning(
                "queue_enqueue_failed_db_poll_fallback",
                extra={"document_id": str(document.id), "run_id": str(run.id)},
            )

        loaded = get_owned_document(db, user_id=user.id, document_id=document.id)
        payload = document_summary(loaded) if loaded is not None else document_summary(document)
        payload["duplicate_of"] = str(duplicate_id) if duplicate_id else None
        return JSONResponse(payload, status_code=201)

    @app.get("/api/v1/documents")
    def list_documents(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        documents = list_owned_documents(db, user_id=user.id)
        return {"documents": [document_summary(item) for item in documents]}

    @app.get("/api/v1/documents/{document_id}")
    def get_document(
        document_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        document = get_owned_document(
            db,
            user_id=user.id,
            document_id=document_id,
            with_evidence=True,
        )
        if document is None:
            raise api_error(404, "DOCUMENT_NOT_FOUND", "Document not found")
        return document_detail(document)

    @app.get("/api/v1/documents/{document_id}/status")
    def get_document_status(
        document_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        document = get_owned_document(db, user_id=user.id, document_id=document_id)
        if document is None:
            raise api_error(404, "DOCUMENT_NOT_FOUND", "Document not found")
        return document_summary(document)

    @app.get("/api/v1/claims")
    def list_claims(
        status: str = "pending",
        document_id: uuid.UUID | None = None,
        section: str | None = None,
        limit: int = 100,
        offset: int = 0,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        try:
            claims = list_owned_claims(
                db,
                user_id=user.id,
                status=status,
                document_id=document_id,
                section=section,
                limit=limit,
                offset=offset,
            )
        except ClaimReviewError as exc:
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        return {
            "claims": [claim_dict(claim) for claim in claims],
            "counts": claim_queue_counts(db, user_id=user.id),
        }

    @app.post("/api/v1/claims/accept-all")
    def accept_all_pending_claims(
        document_id: uuid.UUID | None = None,
        section: str | None = None,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        try:
            claims = accept_pending_claims(
                db,
                user_id=user.id,
                document_id=document_id,
                section=section,
            )
            db.commit()
        except ClaimValidationError as exc:
            db.rollback()
            raise api_error(422, "INVALID_CLAIM_VALUE", str(exc)) from exc
        except ClaimReviewError as exc:
            db.rollback()
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        return {
            "accepted_count": len(claims),
            "claims": [claim_dict(claim) for claim in claims],
            "counts": claim_queue_counts(db, user_id=user.id),
        }

    @app.get("/api/v1/claims/{claim_id}")
    def get_claim(
        claim_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        claim = get_owned_claim(db, user_id=user.id, claim_id=claim_id)
        if claim is None:
            raise api_error(404, "CLAIM_NOT_FOUND", "Claim not found")
        return {"claim": claim_dict(claim)}

    @app.post("/api/v1/claims/{claim_id}/accept")
    def accept_claim_endpoint(
        claim_id: uuid.UUID,
        payload: ClaimEditRequest | None = None,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        claim = get_owned_claim(
            db, user_id=user.id, claim_id=claim_id, for_update=True
        )
        if claim is None:
            raise api_error(404, "CLAIM_NOT_FOUND", "Claim not found")
        try:
            normalized = None
            if payload is not None and payload.normalized_value is not None:
                normalized = payload.normalized_value
            accept_claim(
                db,
                claim,
                user_id=user.id,
                normalized_value=normalized,
            )
            db.commit()
        except ClaimValidationError as exc:
            db.rollback()
            raise api_error(422, "INVALID_CLAIM_VALUE", str(exc)) from exc
        except ClaimReviewError as exc:
            db.rollback()
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        return {"claim": claim_dict(claim)}

    @app.post("/api/v1/claims/{claim_id}/edit")
    def edit_claim_endpoint(
        claim_id: uuid.UUID,
        payload: ClaimEditRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        claim = get_owned_claim(
            db, user_id=user.id, claim_id=claim_id, for_update=True
        )
        if claim is None:
            raise api_error(404, "CLAIM_NOT_FOUND", "Claim not found")
        try:
            edit_claim(
                db,
                claim,
                user_id=user.id,
                normalized_value=payload.normalized_value,
            )
            db.commit()
        except ClaimValidationError as exc:
            db.rollback()
            raise api_error(422, "INVALID_CLAIM_VALUE", str(exc)) from exc
        except ClaimReviewError as exc:
            db.rollback()
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        return {"claim": claim_dict(claim)}

    @app.post("/api/v1/claims/{claim_id}/reject")
    def reject_claim_endpoint(
        claim_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        claim = get_owned_claim(
            db, user_id=user.id, claim_id=claim_id, for_update=True
        )
        if claim is None:
            raise api_error(404, "CLAIM_NOT_FOUND", "Claim not found")
        reject_claim(db, claim, user_id=user.id)
        db.commit()
        return {"claim": claim_dict(claim)}

    @app.post("/api/v1/claims/{claim_id}/reset")
    def reset_claim_endpoint(
        claim_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        claim = get_owned_claim(
            db, user_id=user.id, claim_id=claim_id, for_update=True
        )
        if claim is None:
            raise api_error(404, "CLAIM_NOT_FOUND", "Claim not found")
        reset_claim(db, claim, user_id=user.id)
        db.commit()
        return {"claim": claim_dict(claim)}

    @app.get("/api/v1/profile")
    def get_profile(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        return profile_dict(db, user_id=user.id)

    @app.get("/api/v1/profile/export")
    def export_profile(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        data = profile_dict(db, user_id=user.id)
        payload = {
            "schema_version": "careerpilot-profile-v1",
            "exported_at": utcnow().isoformat(),
            **data,
        }
        return JSONResponse(
            payload,
            headers={
                "Content-Disposition": 'attachment; filename="careerpilot-reviewed-profile.json"'
            },
        )

    @app.post("/api/v1/jobs", status_code=201)
    def create_job(
        payload: JobDescriptionRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        try:
            job = create_job_record(
                db,
                user_id=user.id,
                title=payload.title,
                company=payload.company,
                raw_text=payload.text,
                location=payload.location,
                source=payload.source,
                source_url=payload.source_url,
            )
            db.commit()
        except ValueError as exc:
            db.rollback()
            raise api_error(422, "INVALID_JOB_DESCRIPTION", str(exc)) from exc
        return JSONResponse({"job": job_detail(job)}, status_code=201)

    @app.post("/api/v1/jobs/search")
    def search_jobs(
        payload: JobSearchRequest,
        request: Request,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        settings_obj: Settings = request.app.state.settings
        enforce_rate_limit(
            request,
            "search:jobs",
            settings_obj.upload_rate_limit_per_minute,
        )
        if not payload.job_title.strip():
            raise api_error(422, "INVALID_SEARCH_REQUEST", "job_title is required")
        profile_data = profile_dict(db, user_id=user.id)
        try:
            return search_web_jobs(
                payload.job_title,
                profile_data,
                location=payload.location,
                limit=min(payload.limit, settings_obj.job_search_max_results),
                timeout=settings_obj.job_search_timeout_seconds,
                adzuna_app_id=settings_obj.adzuna_app_id,
                adzuna_app_key=settings_obj.adzuna_app_key,
                adzuna_country=settings_obj.adzuna_country,
                rapidapi_key=settings_obj.rapidapi_key,
            )
        except ValueError as exc:
            raise api_error(422, "INVALID_SEARCH_REQUEST", str(exc)) from exc

    @app.post("/api/v1/jobs/search-auto")
    def search_jobs_auto(
        request: Request,
        payload: JobAutoSearchRequest | None = None,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        settings_obj: Settings = request.app.state.settings
        enforce_rate_limit(
            request,
            "search:jobs:auto",
            settings_obj.upload_rate_limit_per_minute,
        )
        profile_data = profile_dict(db, user_id=user.id)
        options = payload or JobAutoSearchRequest()
        try:
            return search_web_jobs_for_profile(
                profile_data,
                location=options.location,
                limit=min(options.limit, settings_obj.job_search_max_results),
                timeout=settings_obj.job_search_timeout_seconds,
                adzuna_app_id=settings_obj.adzuna_app_id,
                adzuna_app_key=settings_obj.adzuna_app_key,
                adzuna_country=settings_obj.adzuna_country,
                rapidapi_key=settings_obj.rapidapi_key,
            )
        except ValueError as exc:
            raise api_error(422, "PROFILE_NOT_READY", str(exc)) from exc

    @app.post("/api/v1/jobs/upload", status_code=201)
    def create_job_from_file(
        request: Request,
        file: UploadFile = File(...),
        title: str | None = Form(default=None),
        company: str | None = Form(default=None),
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        settings_obj: Settings = request.app.state.settings
        enforce_rate_limit(
            request,
            "upload:job",
            settings_obj.upload_rate_limit_per_minute,
        )
        try:
            sanitized_name, extension, _expected_mime = validate_metadata(
                file.filename, file.content_type
            )
        except UploadValidationError as exc:
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        if extension not in {".pdf", ".docx", ".txt"}:
            file.file.close()
            raise api_error(
                415,
                "UNSUPPORTED_FORMAT",
                "Job description file must be PDF, DOCX, or TXT",
            )
        title_value = (title or "").strip()[:200] or None
        company_value = (company or "").strip()[:200] or None
        try:
            with tempfile.TemporaryDirectory(prefix="careerpilot-job-") as temp_dir:
                path = Path(temp_dir) / sanitized_name
                size = 0
                with path.open("wb") as target:
                    while True:
                        chunk = file.file.read(64 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > settings_obj.max_upload_bytes:
                            raise api_error(
                                413,
                                "FILE_TOO_LARGE",
                                "Upload exceeds maximum allowed size",
                            )
                        target.write(chunk)
                if size == 0:
                    raise api_error(400, "EMPTY_FILE", "Uploaded file is empty")
                try:
                    validate_content(path, extension)
                except UploadValidationError as exc:
                    raise api_error(exc.status_code, exc.code, exc.message) from exc
                result = DefaultDocumentProcessor().process(path, DocumentType.OTHER)
                if result.status == ResultStatus.REFUSED:
                    raise api_error(
                        422,
                        result.error_code or "UNREADABLE_FILE",
                        result.error_message or "Could not read job description file",
                    )
                text_parts = [
                    block.text
                    for page in result.pages
                    for block in page.blocks
                    if block.text and block.text.strip()
                ]
                raw_text = "\n".join(text_parts).strip()
                if not raw_text:
                    raise api_error(
                        422,
                        "UNREADABLE_FILE",
                        "No readable text found in job description file",
                    )
        finally:
            file.file.close()
        job = create_job_record(
            db,
            user_id=user.id,
            title=title_value,
            company=company_value,
            raw_text=raw_text,
        )
        db.commit()
        return JSONResponse({"job": job_detail(job)}, status_code=201)

    @app.get("/api/v1/jobs")
    def list_jobs(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        jobs = list_owned_jobs(db, user_id=user.id)
        return {"jobs": [job_summary(job) for job in jobs]}

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(
        job_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        job = get_owned_job(db, user_id=user.id, job_id=job_id)
        if job is None:
            raise api_error(404, "JOB_NOT_FOUND", "Job description not found")
        return {"job": job_detail(job)}

    @app.post("/api/v1/jobs/{job_id}/analyze")
    def reanalyze_job(
        job_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        job = get_owned_job(db, user_id=user.id, job_id=job_id, for_update=True)
        if job is None:
            raise api_error(404, "JOB_NOT_FOUND", "Job description not found")
        refresh_job(db, job, user_id=user.id)
        db.commit()
        return {"job": job_detail(job)}

    @app.delete("/api/v1/jobs/{job_id}")
    def delete_job(
        job_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        job = get_owned_job(db, user_id=user.id, job_id=job_id, for_update=True)
        if job is None:
            raise api_error(404, "JOB_NOT_FOUND", "Job description not found")
        delete_job_record(db, job, user_id=user.id)
        db.commit()
        return {"status": "deleted", "job_id": str(job_id)}

    @app.post("/api/v1/applications", status_code=201)
    def create_application_endpoint(
        payload: ApplicationCreateRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        try:
            app_record = create_application(
                db,
                user_id=user.id,
                job_description_id=payload.job_description_id,
                title=payload.title,
                company=payload.company,
                status=payload.status,
                applied_at=payload.applied_at,
                notes=payload.notes,
            )
            db.commit()
        except ApplicationError as exc:
            db.rollback()
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        return JSONResponse(
            {"application": application_detail(app_record)}, status_code=201
        )

    @app.get("/api/v1/applications")
    def list_applications(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        apps = list_owned_applications(db, user_id=user.id)
        return {"applications": [application_summary(app_record) for app_record in apps]}

    @app.get("/api/v1/applications/{application_id}")
    def get_application(
        application_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        app_record = get_owned_application(
            db, user_id=user.id, application_id=application_id
        )
        if app_record is None:
            raise api_error(404, "APPLICATION_NOT_FOUND", "Application not found")
        return {"application": application_detail(app_record)}

    @app.patch("/api/v1/applications/{application_id}")
    def update_application_endpoint(
        application_id: uuid.UUID,
        payload: ApplicationUpdateRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        app_record = get_owned_application(
            db, user_id=user.id, application_id=application_id, for_update=True
        )
        if app_record is None:
            raise api_error(404, "APPLICATION_NOT_FOUND", "Application not found")
        fields = payload.model_dump(exclude_unset=True)
        kwargs: dict[str, Any] = {}
        for field_name in ("status", "title", "company", "applied_at", "notes"):
            if field_name in fields:
                kwargs[field_name] = fields[field_name]
        try:
            update_application(db, app_record, user_id=user.id, **kwargs)
            db.commit()
        except ApplicationError as exc:
            db.rollback()
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        return {"application": application_detail(app_record)}

    @app.post("/api/v1/applications/{application_id}/cover-letter")
    def generate_cover_letter_endpoint(
        application_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        app_record = get_owned_application(
            db, user_id=user.id, application_id=application_id, for_update=True
        )
        if app_record is None:
            raise api_error(404, "APPLICATION_NOT_FOUND", "Application not found")
        try:
            generate_application_cover_letter(db, app_record, user_id=user.id)
            db.commit()
        except ApplicationError as exc:
            db.rollback()
            raise api_error(exc.status_code, exc.code, exc.message) from exc
        return {"application": application_detail(app_record)}

    @app.delete("/api/v1/applications/{application_id}")
    def delete_application(
        application_id: uuid.UUID,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        app_record = get_owned_application(
            db, user_id=user.id, application_id=application_id, for_update=True
        )
        if app_record is None:
            raise api_error(404, "APPLICATION_NOT_FOUND", "Application not found")
        delete_application_record(db, app_record, user_id=user.id)
        db.commit()
        return {"status": "deleted", "application_id": str(application_id)}

    @app.post("/api/v1/profile/claims", status_code=201)
    def add_manual_profile_claim(
        payload: ManualClaimRequest,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        try:
            claim = add_manual_claim(
                db,
                user_id=user.id,
                field_path=payload.field_path,
                normalized_value=payload.normalized_value,
                raw_value=payload.raw_value,
            )
            db.commit()
        except ClaimValidationError as exc:
            db.rollback()
            raise api_error(422, "INVALID_CLAIM_VALUE", str(exc)) from exc
        return JSONResponse({"claim": claim_dict(claim)}, status_code=201)

    @app.delete("/api/v1/documents/{document_id}")
    def delete_document(
        document_id: uuid.UUID,
        request: Request,
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> dict:
        storage: LocalObjectStorage = request.app.state.storage
        document = get_owned_document(
            db,
            user_id=user.id,
            document_id=document_id,
            for_update=True,
        )
        if document is None:
            raise api_error(404, "DOCUMENT_NOT_FOUND", "Document not found")
        storage_key = document.storage_key
        before = {
            "document_id": str(document.id),
            "document_type": document.document_type,
            "status": document.status,
            "mime_type": document.mime_type,
            "size_bytes": document.size_bytes,
            "sha256": document.sha256,
            "storage_key": storage_key,
        }
        remove_document_claims(db, document)
        db.delete(document)
        add_audit_event(
            db,
            user_id=user.id,
            actor="user",
            entity_type="document",
            entity_id=document_id,
            action="document.deleted",
            before_state=before,
            after_state={"deleted": True, "hard_delete": True},
        )
        db.commit()
        try:
            storage.delete(storage_key)
        except StorageError:
            logger.warning(
                "document_storage_cleanup_failed",
                extra={"document_id": str(document_id)},
            )
        return {"status": "deleted", "document_id": str(document_id)}

    return app


_INDEX_HTML = Path(__file__).with_name("index.html").read_text(encoding="utf-8")


app = create_app()
