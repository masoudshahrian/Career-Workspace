"""Minimal FastAPI skeleton for Phase 1; ingestion endpoints arrive in Phase 2."""

from __future__ import annotations

from fastapi import FastAPI

from ocr_adapter import PIPELINE_VERSION

app = FastAPI(title="CareerPilot API", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "api",
        "pipeline_version": PIPELINE_VERSION,
        "phase": "phase-1-skeleton",
    }
