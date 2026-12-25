"""Registration, password authentication, and DB-backed opaque sessions."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import AuditEvent, CandidateProfile, User, UserSession
from .security import (
    hash_password,
    hash_session_token,
    new_session_token,
    verify_password,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_email(email: str) -> str:
    normalized = normalize_email(email)
    if len(normalized) > 320 or not _EMAIL_RE.match(normalized):
        raise ValueError("Invalid email address")
    return normalized


def validate_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(password) > 1024:
        raise ValueError("Password is too long")
    return password


def add_audit_event(
    session: Session,
    *,
    user_id: uuid.UUID | None,
    actor: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    action: str,
    before_state: dict | None = None,
    after_state: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        user_id=user_id,
        actor=actor,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        before_state=before_state,
        after_state=after_state,
    )
    session.add(event)
    return event


def register_user(
    session: Session, *, email: str, password: str, display_name: str | None = None
) -> User:
    normalized = validate_email(email)
    validated_password = validate_password(password)
    existing = session.scalar(select(User.id).where(User.email == normalized))
    if existing is not None:
        raise ValueError("EMAIL_TAKEN")
    name = (display_name or "").strip()[:200] or None
    user = User(
        email=normalized,
        password_hash=hash_password(validated_password),
        display_name=name,
    )
    session.add(user)
    session.flush()
    profile = CandidateProfile(user_id=user.id)
    session.add(profile)
    add_audit_event(
        session,
        user_id=user.id,
        actor="user",
        entity_type="user",
        entity_id=user.id,
        action="user.registered",
        after_state={"email": normalized, "display_name": name},
    )
    session.flush()
    return user


def authenticate_user(session: Session, *, email: str, password: str) -> User | None:
    normalized = normalize_email(email)
    user = session.scalar(select(User).where(User.email == normalized))
    if user is None or not user.is_active or not user.password_hash:
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def create_session(session: Session, user: User, *, ttl_hours: int) -> str:
    token = new_session_token()
    now = utcnow()
    record = UserSession(
        user_id=user.id,
        token_hash=hash_session_token(token),
        created_at=now,
        expires_at=now + timedelta(hours=max(1, ttl_hours)),
    )
    session.add(record)
    return token


def resolve_session_user(session: Session, token: str | None) -> User | None:
    if not token:
        return None
    token_hash = hash_session_token(token)
    now = utcnow()
    user = session.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            User.is_active.is_(True),
        )
    )
    return user


def revoke_session(session: Session, token: str | None) -> bool:
    if not token:
        return False
    result = session.execute(
        update(UserSession)
        .where(
            UserSession.token_hash == hash_session_token(token),
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=utcnow())
    )
    return bool(result.rowcount)
