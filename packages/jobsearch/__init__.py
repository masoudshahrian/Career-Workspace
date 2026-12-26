"""Internet job discovery for reviewed CareerPilot profiles."""

from .web import (
    RawJob,
    fetch_adzuna,
    fetch_jobicy,
    fetch_remotive,
    profile_keywords,
    rank_listings,
    search_web_jobs,
)

__all__ = [
    "RawJob",
    "fetch_adzuna",
    "fetch_jobicy",
    "fetch_remotive",
    "profile_keywords",
    "rank_listings",
    "search_web_jobs",
]
