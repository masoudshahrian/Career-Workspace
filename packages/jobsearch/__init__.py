"""Internet job discovery for reviewed CareerPilot profiles."""

from .web import (
    RawJob,
    fetch_adzuna,
    fetch_arbeitnow,
    fetch_himalayas,
    fetch_jobicy,
    fetch_jobtech,
    fetch_jsearch,
    fetch_remoteok,
    fetch_remotive,
    fetch_workingnomads,
    fetch_weworkremotely,
    profile_keywords,
    profile_queries,
    rank_listings,
    search_web_jobs,
    search_web_jobs_for_profile,
)

__all__ = [
    "RawJob",
    "fetch_adzuna",
    "fetch_arbeitnow",
    "fetch_himalayas",
    "fetch_jobicy",
    "fetch_jobtech",
    "fetch_jsearch",
    "fetch_remoteok",
    "fetch_remotive",
    "fetch_workingnomads",
    "fetch_weworkremotely",
    "profile_keywords",
    "profile_queries",
    "rank_listings",
    "search_web_jobs",
    "search_web_jobs_for_profile",
]
