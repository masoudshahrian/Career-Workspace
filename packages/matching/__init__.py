"""Deterministic job-description matching for Phase 4."""

from .cover_letter import generate_cover_letter
from .jd import (
    MAX_TERMS,
    ProfileEvidence,
    RequirementTerm,
    analyze_job_description,
    build_profile_evidence,
    contains_alias,
    extract_requirement_terms,
)

__all__ = [
    "MAX_TERMS",
    "ProfileEvidence",
    "RequirementTerm",
    "analyze_job_description",
    "build_profile_evidence",
    "contains_alias",
    "extract_requirement_terms",
    "generate_cover_letter",
]
