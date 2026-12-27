"""Internet job discovery for reviewed CareerPilot profiles."""

from .web import (
    RawJob,
    fetch_adzuna,
    fetch_jobicy,
    fetch_remotive,
    profile_keywords,
    profile_queries,
    rank_listings,
    search_web_jobs,
    search_web_jobs_for_profile,
)

__all__ = [
    "RawJob",
    "fetch_adzuna",
    "fetch_jobicy",
    "fetch_remotive",
    "profile_keywords",
    "profile_queries",
    "rank_listings",
    "search_web_jobs",
    "search_web_jobs_for_profile",
]
