"""Retention purge CLI: hard-delete documents older than RETENTION_DAYS.

Run periodically (cron/systemd timer/compose job) according to the deployment
runbook. Only metadata is printed and audited; document text is never logged.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from persistence.auth import add_audit_event
from persistence.config import Settings
from persistence.db import make_engine, make_session_factory
from persistence.models import Document
from persistence.repository import document_summary
from persistence.review import remove_document_claims

from .storage import LocalObjectStorage, StorageError


def purge_expired_documents(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    older_than_days: int | None = None,
    now: datetime | None = None,
) -> dict:
    days = settings.retention_days if older_than_days is None else int(older_than_days)
    if days < 0:
        return {"purged": 0, "skipped": True, "reason": "negative retention days"}
    current = now or datetime.now(timezone.utc)
    cutoff = current - timedelta(days=days)
    storage = LocalObjectStorage(settings.storage_dir)
    storage_keys: list[str] = []
    purged = 0
    with session_factory() as session:
        documents = list(
            session.scalars(
                select(Document).where(Document.uploaded_at < cutoff)
            ).all()
        )
        for document in documents:
            before = document_summary(document)
            document_id = document.id
            storage_keys.append(document.storage_key)
            remove_document_claims(session, document)
            session.delete(document)
            add_audit_event(
                session,
                user_id=None,
                actor="system",
                entity_type="document",
                entity_id=document_id,
                action="document.retention_purged",
                before_state={
                    "document_id": str(document_id),
                    "status": before.get("status"),
                    "size_bytes": before.get("size_bytes"),
                    "sha256": before.get("sha256"),
                },
                after_state={"deleted": True, "hard_delete": True, "reason": "retention"},
            )
            purged += 1
        session.commit()
    cleanup_failures = 0
    for key in storage_keys:
        try:
            storage.delete(key)
        except StorageError:
            cleanup_failures += 1
    return {
        "purged": purged,
        "storage_cleanup_failures": cleanup_failures,
        "cutoff": cutoff.isoformat(),
        "older_than_days": days,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CareerPilot document retention purge")
    parser.add_argument("--days", type=int, default=None, help="Override RETENTION_DAYS")
    parser.add_argument("--dry-run", action="store_true", help="Count without deleting")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)
    try:
        days = settings.retention_days if args.days is None else args.days
        if args.dry_run:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            with session_factory() as session:
                count = len(session.scalars(select(Document).where(Document.uploaded_at < cutoff)).all())
            print(json.dumps({"dry_run": True, "would_purge": count, "older_than_days": days}))
            return 0
        result = purge_expired_documents(
            session_factory, settings, older_than_days=days
        )
        print(json.dumps(result))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
