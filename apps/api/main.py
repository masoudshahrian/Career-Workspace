"""FastAPI application for Phase 2 secure ingestion and evidence store."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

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
from ocr_adapter import PIPELINE_VERSION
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
    app = FastAPI(title="CareerPilot API", version="0.2.0")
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
            "phase": "phase-2-ingestion",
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
        before = {
            "document_id": str(document.id),
            "document_type": document.document_type,
            "status": document.status,
            "mime_type": document.mime_type,
            "size_bytes": document.size_bytes,
            "sha256": document.sha256,
            "storage_key": document.storage_key,
        }
        try:
            storage.delete(document.storage_key)
        except StorageError as exc:
            raise api_error(500, "STORAGE_ERROR", "Could not delete stored object") from exc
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
        return {"status": "deleted", "document_id": str(document_id)}

    return app


_INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CareerPilot AI</title>
<style>
body{font-family:system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1f2933}
section{border:1px solid #d9e2ec;border-radius:8px;padding:1rem;margin:1rem 0}
input,select,button{font:inherit;padding:.4rem;margin:.2rem}
table{width:100%;border-collapse:collapse;margin-top:.5rem}
td,th{border-bottom:1px solid #e4e7eb;text-align:left;padding:.35rem;font-size:.9rem}
.status{font-weight:600}
.hint{color:#52606d;font-size:.85rem}
</style>
</head>
<body>
<h1>CareerPilot AI <small class="hint">Phase 2 ingestion</small></h1>
<p id="who" class="hint">Checking session...</p>
<section id="auth-section">
  <h2>Sign in or register</h2>
  <form id="auth-form">
    <input id="email" type="email" placeholder="Email" required>
    <input id="password" type="password" placeholder="Password (min 8 chars)" minlength="8" required>
    <input id="display-name" type="text" placeholder="Display name (register only)">
    <button type="submit" data-action="login">Login</button>
    <button type="submit" data-action="register">Register</button>
  </form>
</section>
<section id="upload-section" hidden>
  <h2>Upload career document</h2>
  <form id="upload-form">
    <input id="file" type="file" accept=".pdf,.docx,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp" required>
    <select id="doc-type">
      <option value="cv">CV</option>
      <option value="cover_letter">Cover letter</option>
      <option value="other">Other</option>
    </select>
    <button type="submit">Upload</button>
    <span id="upload-msg" class="hint"></span>
  </form>
  <button id="logout">Logout</button>
</section>
<section id="docs-section" hidden>
  <h2>Documents and processing progress</h2>
  <p class="hint">Status refreshes automatically every 2 seconds.</p>
  <table>
    <thead><tr><th>File</th><th>Status</th><th>Run</th><th>Attempts</th><th>Pages/Blocks</th><th>Error</th><th></th></tr></thead>
    <tbody id="docs-body"></tbody>
  </table>
</section>
<script>
const who=document.getElementById('who');
const authSection=document.getElementById('auth-section');
const uploadSection=document.getElementById('upload-section');
const docsSection=document.getElementById('docs-section');
const docsBody=document.getElementById('docs-body');
let authMode='login';

document.querySelectorAll('#auth-form button').forEach(btn=>btn.addEventListener('click',()=>{authMode=btn.dataset.action;}));
document.getElementById('auth-form').addEventListener('submit',async ev=>{
  ev.preventDefault();
  const body={email:document.getElementById('email').value,password:document.getElementById('password').value};
  if(authMode==='register'){body.display_name=document.getElementById('display-name').value||null;}
  const resp=await fetch('/api/v1/auth/'+authMode,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const data=await resp.json();
  if(!resp.ok){alert((data.detail&&data.detail.message)||'Authentication failed');return;}
  await refresh();
});
document.getElementById('logout').addEventListener('click',async()=>{
  await fetch('/api/v1/auth/logout',{method:'POST'});
  await refresh();
});
document.getElementById('upload-form').addEventListener('submit',async ev=>{
  ev.preventDefault();
  const form=new FormData();
  form.append('file',document.getElementById('file').files[0]);
  form.append('document_type',document.getElementById('doc-type').value);
  document.getElementById('upload-msg').textContent='Uploading...';
  const resp=await fetch('/api/v1/documents',{method:'POST',body:form});
  const data=await resp.json();
  if(!resp.ok){document.getElementById('upload-msg').textContent=(data.detail&&data.detail.message)||'Upload failed';return;}
  document.getElementById('upload-msg').textContent='Queued: '+data.id+(data.duplicate_of?' (duplicate warning)':'');
  document.getElementById('upload-form').reset();
  await refresh();
});
async function refresh(){
  const meResp=await fetch('/api/v1/auth/me');
  if(!meResp.ok){who.textContent='Not signed in';authSection.hidden=false;uploadSection.hidden=true;docsSection.hidden=true;return;}
  const me=await meResp.json();
  who.textContent='Signed in as '+(me.user.display_name||me.user.email);
  authSection.hidden=true;uploadSection.hidden=false;docsSection.hidden=false;
  const resp=await fetch('/api/v1/documents');
  if(!resp.ok)return;
  const data=await resp.json();
  docsBody.innerHTML='';
  for(const doc of data.documents){
    const run=doc.latest_run||{};
    const tr=document.createElement('tr');
    const cells=[doc.original_filename,doc.status,run.status||'-',(run.attempts||0)+'/'+(run.max_attempts||0),doc.page_count+'/'+doc.block_count,run.error_code||''];
    for(const value of cells){const td=document.createElement('td');td.textContent=value;tr.appendChild(td);}
    const td=document.createElement('td');const btn=document.createElement('button');btn.textContent='Delete';
    btn.addEventListener('click',async()=>{if(confirm('Delete this document and its evidence?')){await fetch('/api/v1/documents/'+doc.id,{method:'DELETE'});await refresh();}});
    td.appendChild(btn);tr.appendChild(td);docsBody.appendChild(tr);
  }
}
refresh();
setInterval(()=>{if(!docsSection.hidden)refresh();},2000);
</script>
</body>
</html>
"""


app = create_app()
