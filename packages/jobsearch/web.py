"""Internet job search providers and deterministic CV-based ranking (Phase 4 extension).

Uses public no-key job APIs (Remotive, Jobicy) by default and adds Adzuna when
credentials are configured. Listings are ranked only against the reviewed
canonical profile using the deterministic matcher.
"""

from __future__ import annotations

import html
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from matching import analyze_job_description

USER_AGENT = "CareerPilotAI/1.0 (+local job discovery; contact: local user)"
MAX_DESCRIPTION_CHARS = 4000


@dataclass(frozen=True)
class RawJob:
    source: str
    external_id: str
    title: str
    company: str
    location: str
    remote: bool | None
    url: str
    tags: tuple[str, ...]
    description: str
    published_at: str | None = None


def _get_json(url: str, params: dict[str, Any] | None, timeout: float) -> Any:
    if params:
        query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
        if query:
            url = f"{url}?{query}"
    request = Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URLs
        payload = response.read()
    return json.loads(payload.decode("utf-8", errors="replace"))


def _strip_html(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", value, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _clip(text: str, length: int = MAX_DESCRIPTION_CHARS) -> str:
    return text[:length].strip()


def fetch_remotive(title: str, *, timeout: float) -> list[RawJob]:
    payload = _get_json(
        "https://remotive.com/api/remote-jobs",
        {"search": title},
        timeout,
    )
    jobs: list[RawJob] = []
    for item in payload.get("jobs", []) or []:
        url = str(item.get("url") or "").strip()
        job_title = str(item.get("title") or "").strip()
        if not url or not job_title:
            continue
        jobs.append(
            RawJob(
                source="remotive",
                external_id=str(item.get("id") or url),
                title=job_title,
                company=str(item.get("company_name") or "").strip(),
                location=str(item.get("candidate_required_location") or "Remote").strip(),
                remote=True,
                url=url,
                tags=tuple(str(tag) for tag in (item.get("tags") or []) if str(tag).strip()),
                description=_clip(_strip_html(item.get("description"))),
                published_at=str(item.get("publication_date") or "")
                or None,
            )
        )
    return jobs


def fetch_jobicy(title: str, keywords: list[str], *, timeout: float) -> list[RawJob]:
    params: dict[str, Any] = {"count": 30}
    if keywords:
        params["tag"] = keywords[0]
    payload = _get_json("https://jobicy.com/api/v2/remote-jobs", params, timeout)
    title_tokens = {
        token.lower()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]*", title)
        if len(token) >= 3
    }
    jobs: list[RawJob] = []
    for item in payload.get("jobs", []) or []:
        url = str(item.get("url") or "").strip()
        job_title = str(item.get("jobTitle") or "").strip()
        if not url or not job_title:
            continue
        description = _clip(
            _strip_html(item.get("jobDescription") or item.get("jobExcerpt"))
        )
        haystack = f"{job_title} {description}".lower()
        if title_tokens and not any(token in haystack for token in title_tokens):
            continue
        jobs.append(
            RawJob(
                source="jobicy",
                external_id=str(item.get("id") or url),
                title=job_title,
                company=str(item.get("companyName") or "").strip(),
                location=str(item.get("jobGeo") or "Remote").strip(),
                remote=True,
                url=url,
                tags=tuple(
                    str(tag)
                    for tag in (item.get("jobIndustry") or [])
                    if str(tag).strip()
                ),
                description=description,
                published_at=str(item.get("pubDate") or "") or None,
            )
        )
    return jobs


def fetch_adzuna(
    title: str,
    location: str | None,
    *,
    app_id: str,
    app_key: str,
    country: str,
    timeout: float,
    limit: int,
) -> list[RawJob]:
    payload = _get_json(
        f"https://api.adzuna.com/v1/api/jobs/{country}/search/1",
        {
            "app_id": app_id,
            "app_key": app_key,
            "what": title,
            "where": location,
            "results_per_page": max(1, min(limit, 50)),
            "content-type": "application/json",
        },
        timeout,
    )
    jobs: list[RawJob] = []
    for item in payload.get("results", []) or []:
        url = str(item.get("redirect_url") or "").strip()
        job_title = str(item.get("title") or "").strip()
        if not url or not job_title:
            continue
        company = item.get("company") or {}
        location_obj = item.get("location") or {}
        jobs.append(
            RawJob(
                source="adzuna",
                external_id=str(item.get("id") or url),
                title=job_title,
                company=str(company.get("display_name") or "").strip(),
                location=str(location_obj.get("display_name") or location or "").strip(),
                remote=None,
                url=url,
                tags=tuple(
                    str(tag)
                    for tag in [((item.get("category") or {}).get("label"))]
                    if tag
                ),
                description=_clip(_strip_html(item.get("description"))),
                published_at=str(item.get("created") or "") or None,
            )
        )
    return jobs


def profile_keywords(profile_data: dict[str, Any]) -> list[str]:
    keywords: list[str] = []
    for row in profile_data.get("skills") or []:
        name = str(row.get("name") or "").strip()
        normalized = str(row.get("normalized_name") or "").strip()
        candidate = normalized or name
        if candidate and candidate not in keywords:
            keywords.append(candidate)
    return keywords[:8]


def profile_queries(profile_data: dict[str, Any]) -> list[str]:
    """Derive up to three job-search queries from the reviewed profile only."""

    profile = profile_data.get("profile") or {}
    candidates: list[str] = []
    headline = str(profile.get("headline") or "").strip()
    if headline:
        candidates.append(headline)
    for row in reversed(profile_data.get("experiences") or []):
        title = str(row.get("title") or "").strip()
        if title:
            candidates.append(title)
    for row in profile_data.get("skills") or []:
        name = str(row.get("name") or "").strip()
        if name:
            candidates.append(name)
    queries: list[str] = []
    seen: set[str] = set()
    for value in candidates:
        cleaned = re.sub(r"\s+", " ", value)[:120].strip()
        key = cleaned.casefold()
        if not cleaned or key in seen:
            continue
        seen.add(key)
        queries.append(cleaned)
        if len(queries) >= 3:
            break
    return queries


def _dedupe(jobs: list[RawJob]) -> list[RawJob]:
    seen: set[tuple[str, str]] = set()
    result: list[RawJob] = []
    for job in jobs:
        marker = (job.title.lower().strip(), job.company.lower().strip())
        if marker in seen:
            continue
        if not job.url.lower().startswith(("http://", "https://")):
            continue
        seen.add(marker)
        result.append(job)
    return result


def rank_listings(
    jobs: list[RawJob],
    profile_data: dict[str, Any],
) -> list[dict[str, Any]]:
    ranked: list[tuple[tuple[int, float, int], dict[str, Any]]] = []
    for job in jobs:
        combined = " ".join(
            part
            for part in (
                job.title,
                job.company,
                " ".join(job.tags),
                job.description,
            )
            if part
        )
        analysis = analyze_job_description(combined, profile_data)
        matched_terms = [str(item.get("label") or item.get("term")) for item in analysis["matched"]]
        gap_terms = [str(item.get("label") or item.get("term")) for item in analysis["gaps"]]
        matched_count = int(analysis["matched_count"])
        gap_count = int(analysis["gap_count"])
        coverage = float(analysis["coverage_percent"])
        entry = {
            "source": job.source,
            "external_id": job.external_id,
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "remote": job.remote,
            "url": job.url,
            "tags": list(job.tags[:10]),
            "published_at": job.published_at,
            "snippet": job.description[:420],
            "description": job.description,
            "match": {
                "matched_terms": matched_terms[:10],
                "gap_terms": gap_terms[:5],
                "matched_count": matched_count,
                "gap_count": gap_count,
                "coverage_percent": coverage,
            },
        }
        ranked.append(((matched_count, coverage, -gap_count), entry))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [entry for _score, entry in ranked]


def search_web_jobs(
    job_title: str,
    profile_data: dict[str, Any],
    *,
    location: str | None = None,
    limit: int = 20,
    timeout: float = 12.0,
    adzuna_app_id: str | None = None,
    adzuna_app_key: str | None = None,
    adzuna_country: str = "gb",
) -> dict[str, Any]:
    title = (job_title or "").strip()
    if not title:
        raise ValueError("job_title is required")
    limit = max(1, min(int(limit), 50))
    keywords = profile_keywords(profile_data)
    providers_used: list[str] = []
    warnings: list[str] = []
    raw_jobs: list[RawJob] = []

    provider_calls: list[tuple[str, Any]] = [
        ("remotive", lambda: fetch_remotive(title, timeout=timeout)),
        ("jobicy", lambda: fetch_jobicy(title, keywords, timeout=timeout)),
    ]
    if adzuna_app_id and adzuna_app_key:
        provider_calls.append(
            (
                "adzuna",
                lambda: fetch_adzuna(
                    title,
                    location,
                    app_id=adzuna_app_id,
                    app_key=adzuna_app_key,
                    country=adzuna_country or "gb",
                    timeout=timeout,
                    limit=limit,
                ),
            )
        )
    if provider_calls:
        with ThreadPoolExecutor(max_workers=min(4, len(provider_calls))) as pool:
            futures = {
                pool.submit(call): name for name, call in provider_calls
            }
            for future in as_completed(futures):
                name = futures[future]
                try:
                    fetched = future.result()
                except (URLError, TimeoutError, OSError, ValueError, KeyError, json.JSONDecodeError):
                    warnings.append(f"{name} unavailable")
                    continue
                if fetched:
                    providers_used.append(name)
                    raw_jobs.extend(fetched)
    unique = _dedupe(raw_jobs)
    ranked = rank_listings(unique, profile_data)[:limit]
    return {
        "query": {
            "job_title": title,
            "location": (location or "").strip() or None,
            "profile_keywords": keywords,
        },
        "providers_used": providers_used,
        "warnings": warnings,
        "total_found": len(unique),
        "results": ranked,
        "profile_row_version": (profile_data.get("profile") or {}).get("row_version"),
        "pending_claims": int(profile_data.get("pending_claims") or 0),
    }


def search_web_jobs_for_profile(
    profile_data: dict[str, Any],
    *,
    location: str | None = None,
    limit: int = 20,
    timeout: float = 12.0,
    adzuna_app_id: str | None = None,
    adzuna_app_key: str | None = None,
    adzuna_country: str = "gb",
) -> dict[str, Any]:
    """Search public job APIs using queries derived from the reviewed profile."""

    queries = profile_queries(profile_data)
    if not queries:
        raise ValueError(
            "Add or approve a headline, experience title, or skill before automatic job matching"
        )
    limit = max(1, min(int(limit), 50))
    providers_used: list[str] = []
    warnings: list[str] = []
    per_query: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(3, len(queries))) as pool:
        futures = [
            pool.submit(
                search_web_jobs,
                query,
                profile_data,
                location=location,
                limit=limit,
                timeout=timeout,
                adzuna_app_id=adzuna_app_id,
                adzuna_app_key=adzuna_app_key,
                adzuna_country=adzuna_country,
            )
            for query in queries
        ]
        for query, future in zip(queries, futures):
            try:
                per_query.append(future.result())
            except (URLError, TimeoutError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                warnings.append(f"search failed for {query}: {exc}")

    merged: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    for result in per_query:
        for name in result.get("providers_used", []):
            if name not in providers_used:
                providers_used.append(name)
        for warning in result.get("warnings", []):
            if warning not in warnings:
                warnings.append(warning)
        for item in result.get("results", []):
            url_key = str(item.get("url") or "").strip().lower()
            title_key = (
                str(item.get("title") or "").strip().lower(),
                str(item.get("company") or "").strip().lower(),
            )
            if url_key and url_key in seen_urls:
                continue
            if title_key != ("", "") and title_key in seen_keys:
                continue
            if url_key:
                seen_urls.add(url_key)
            seen_keys.add(title_key)
            merged.append(item)
    merged.sort(
        key=lambda item: (
            -int((item.get("match") or {}).get("matched_count", 0)),
            -float((item.get("match") or {}).get("coverage_percent", 0.0)),
            int((item.get("match") or {}).get("gap_count", 0)),
        )
    )
    return {
        "queries": queries,
        "query": {
            "job_title": queries[0],
            "location": (location or "").strip() or None,
            "profile_keywords": profile_keywords(profile_data),
        },
        "providers_used": providers_used,
        "warnings": warnings,
        "total_found": len(merged),
        "results": merged[:limit],
        "profile_row_version": (profile_data.get("profile") or {}).get("row_version"),
        "pending_claims": int(profile_data.get("pending_claims") or 0),
    }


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
