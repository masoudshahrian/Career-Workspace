"""Internet job search providers and deterministic CV-based ranking.

The default providers are public APIs that do not require credentials:
Remotive, Jobicy, RemoteOK, Arbeitnow, Working Nomads, Himalayas,
We Work Remotely, and JobTech Dev (Sweden's public job board). Adzuna and
JSearch (Google for Jobs via RapidAPI) are added when credentials are
configured. Listings are filtered for query relevance, deduplicated, and
ranked only against the reviewed canonical profile using the deterministic
matcher.
"""

from __future__ import annotations

import gzip
import html
import json
import re
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from matching import analyze_job_description

USER_AGENT = "CareerPilotAI/1.0 (+local job discovery; contact: local user)"
MAX_DESCRIPTION_CHARS = 8000
HIMALAYAS_PAGE_SIZE = 20
HIMALAYAS_MAX_PAGES = 3
JOBTECH_RESULT_LIMIT = 20
JOBICY_RESULT_LIMIT = 30

PROVIDER_ORDER = [
    "remotive",
    "jobicy",
    "remoteok",
    "arbeitnow",
    "workingnomads",
    "himalayas",
    "weworkremotely",
    "jobtech",
    "adzuna",
    "jsearch",
]

_QUERY_STOPWORDS = {
    "a",
    "an",
    "and",
    "for",
    "full",
    "in",
    "intern",
    "junior",
    "lead",
    "of",
    "or",
    "part",
    "principal",
    "remote",
    "senior",
    "staff",
    "the",
    "time",
    "with",
}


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


def _read_response(response: Any) -> bytes:
    payload = response.read()
    encoding = str(response.headers.get("Content-Encoding") or "").lower()
    if "gzip" in encoding:
        return gzip.decompress(payload)
    if "deflate" in encoding:
        try:
            return zlib.decompress(payload)
        except zlib.error:
            return zlib.decompress(payload, -zlib.MAX_WBITS)
    return payload


def _get_json(
    url: str,
    params: dict[str, Any] | None,
    timeout: float,
    extra_headers: dict[str, str] | None = None,
) -> Any:
    if params:
        query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
        if query:
            url = f"{url}?{query}"
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    }
    if extra_headers:
        headers.update(extra_headers)
    request = Request(url, headers=headers)
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URLs
        payload = _read_response(response)
    return json.loads(payload.decode("utf-8", errors="replace"))


def _get_text(url: str, timeout: float, accept: str) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
            "Accept-Encoding": "gzip, deflate",
        },
    )
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https URLs
        return _read_response(response).decode("utf-8", errors="replace")


def _strip_html(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", value, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _clip(text: str, length: int = MAX_DESCRIPTION_CHARS) -> str:
    return text[:length].strip()


def _as_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple, set)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    text = str(value).strip()
    if not text:
        return ()
    if text.startswith("[") and text.endswith("]"):
        try:
            parsed = json.loads(text.replace("'", '"'))
            if isinstance(parsed, list):
                return tuple(str(item).strip() for item in parsed if str(item).strip())
        except (ValueError, TypeError):
            pass
    return tuple(part.strip() for part in text.split(",") if part.strip())


def _iso_from_timestamp(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return str(value)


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
                published_at=str(item.get("publication_date") or "") or None,
            )
        )
    return jobs


def fetch_jobicy(title: str, keywords: list[str], *, timeout: float) -> list[RawJob]:
    tag = title.strip() or (keywords[0] if keywords else "")
    params: dict[str, Any] = {"count": JOBICY_RESULT_LIMIT}
    if tag:
        params["tag"] = tag
    payload = _get_json("https://jobicy.com/api/jobs", params, timeout)
    jobs: list[RawJob] = []
    for item in payload.get("jobs", []) or []:
        url = str(item.get("url") or "").strip()
        job_title = str(item.get("jobTitle") or "").strip()
        if not url or not job_title:
            continue
        description = _clip(
            _strip_html(item.get("jobDescription") or item.get("jobExcerpt"))
        )
        jobs.append(
            RawJob(
                source="jobicy",
                external_id=str(item.get("id") or url),
                title=job_title,
                company=str(item.get("companyName") or "").strip(),
                location=str(item.get("jobGeo") or "Remote").strip(),
                remote=True,
                url=url,
                tags=_as_tuple(item.get("jobIndustry")),
                description=description,
                published_at=str(item.get("pubDate") or "") or None,
            )
        )
    return jobs


def fetch_remoteok(*, timeout: float) -> list[RawJob]:
    payload = _get_json("https://remoteok.com/api", None, timeout)
    jobs: list[RawJob] = []
    for item in payload if isinstance(payload, list) else []:
        if not isinstance(item, dict):
            continue
        job_title = str(item.get("position") or "").strip()
        url = str(item.get("url") or item.get("apply_url") or "").strip()
        if not job_title or not url:
            continue
        jobs.append(
            RawJob(
                source="remoteok",
                external_id=str(item.get("id") or url),
                title=job_title,
                company=str(item.get("company") or "").strip(),
                location=str(item.get("location") or "Remote").strip(),
                remote=True,
                url=url,
                tags=_as_tuple(item.get("tags")),
                description=_clip(_strip_html(item.get("description"))),
                published_at=str(item.get("date") or "") or None,
            )
        )
    return jobs


def fetch_arbeitnow(*, timeout: float) -> list[RawJob]:
    payload = _get_json("https://www.arbeitnow.com/api/job-board-api", {"page": 1}, timeout)
    jobs: list[RawJob] = []
    for item in payload.get("data", []) or []:
        if not isinstance(item, dict):
            continue
        job_title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if not job_title or not url:
            continue
        remote_raw = item.get("remote")
        if isinstance(remote_raw, bool):
            remote: bool | None = remote_raw
        elif remote_raw is None:
            remote = None
        else:
            remote = str(remote_raw).strip().lower() == "true"
        jobs.append(
            RawJob(
                source="arbeitnow",
                external_id=str(item.get("slug") or url),
                title=job_title,
                company=str(item.get("company_name") or "").strip(),
                location=str(item.get("location") or "").strip(),
                remote=remote,
                url=url,
                tags=_as_tuple(item.get("tags")) + _as_tuple(item.get("job_types")),
                description=_clip(_strip_html(item.get("description"))),
                published_at=_iso_from_timestamp(item.get("created_at")),
            )
        )
    return jobs


def fetch_workingnomads(*, timeout: float) -> list[RawJob]:
    payload = _get_json("https://www.workingnomads.com/api/exposed_jobs/", None, timeout)
    jobs: list[RawJob] = []
    for item in payload if isinstance(payload, list) else []:
        if not isinstance(item, dict):
            continue
        job_title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if not job_title or not url:
            continue
        tags_raw = str(item.get("tags") or "")
        jobs.append(
            RawJob(
                source="workingnomads",
                external_id=url,
                title=job_title,
                company=str(item.get("company_name") or "").strip(),
                location=str(item.get("location") or "Remote").strip(),
                remote=True,
                url=url,
                tags=tuple(tag.strip() for tag in tags_raw.split(",") if tag.strip())
                + _as_tuple(item.get("category_name")),
                description=_clip(_strip_html(item.get("description"))),
                published_at=str(item.get("pub_date") or "") or None,
            )
        )
    return jobs


def fetch_himalayas(
    *,
    timeout: float,
    page_size: int = HIMALAYAS_PAGE_SIZE,
    max_pages: int = HIMALAYAS_MAX_PAGES,
) -> list[RawJob]:
    jobs: list[RawJob] = []
    params: dict[str, Any] = {"limit": page_size}
    seen_ids: set[str] = set()
    for _page in range(max_pages):
        payload = _get_json("https://himalayas.app/jobs/api", params, timeout)
        for item in payload.get("jobs", []) or []:
            if not isinstance(item, dict):
                continue
            job_title = str(item.get("title") or "").strip()
            url = str(item.get("applicationLink") or item.get("guid") or "").strip()
            if not job_title or not url:
                continue
            external_id = str(item.get("guid") or url)
            if external_id in seen_ids:
                continue
            seen_ids.add(external_id)
            restrictions = _as_tuple(item.get("locationRestrictions"))
            if restrictions:
                location = ", ".join(restrictions[:3])
                if len(restrictions) > 3:
                    location += f" +{len(restrictions) - 3} more"
            else:
                location = "Remote"
            jobs.append(
                RawJob(
                    source="himalayas",
                    external_id=external_id,
                    title=job_title,
                    company=str(item.get("companyName") or "").strip(),
                    location=location,
                    remote=True,
                    url=url,
                    tags=_as_tuple(item.get("categories"))[:12],
                    description=_clip(_strip_html(item.get("description"))),
                    published_at=_iso_from_timestamp(item.get("pubDate")),
                )
            )
        cursor = payload.get("nextCursor")
        if not cursor:
            break
        params = {"limit": page_size, "cursor": cursor}
    return jobs


def fetch_weworkremotely(*, timeout: float) -> list[RawJob]:
    raw = _get_text(
        "https://weworkremotely.com/remote-jobs.rss",
        timeout,
        "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
    )
    root = ET.fromstring(raw)
    jobs: list[RawJob] = []
    for item in root.findall("./channel/item"):
        def field(name: str) -> str:
            value = item.findtext(name)
            return (value or "").strip()

        raw_title = field("title")
        url = field("link") or field("guid")
        if not raw_title or not url:
            continue
        company = ""
        job_title = raw_title
        if ": " in raw_title:
            company, job_title = raw_title.split(": ", 1)
            company = company.strip()
            job_title = job_title.strip()
        skills = _as_tuple(field("skills"))
        category = field("category")
        tags = tuple(dict.fromkeys((*skills[:8], category))) if category else skills[:8]
        jobs.append(
            RawJob(
                source="weworkremotely",
                external_id=field("guid") or url,
                title=job_title or raw_title,
                company=company,
                location=field("region") or "Remote",
                remote=True,
                url=url,
                tags=tags,
                description=_clip(_strip_html(field("description"))),
                published_at=field("pubDate") or None,
            )
        )
    return jobs


def fetch_jobtech(query: str, *, timeout: float, limit: int = JOBTECH_RESULT_LIMIT) -> list[RawJob]:
    payload = _get_json(
        "https://jobsearch.api.jobtechdev.se/search",
        {"q": query, "limit": max(1, min(limit, 100)), "offset": 0},
        timeout,
    )
    jobs: list[RawJob] = []
    for item in payload.get("hits", []) or []:
        if not isinstance(item, dict):
            continue
        job_title = str(item.get("headline") or "").strip()
        url = str(item.get("webpage_url") or "").strip()
        if not job_title or not url:
            continue
        company_obj = item.get("employer") if isinstance(item.get("employer"), dict) else {}
        address = item.get("workplace_address") if isinstance(item.get("workplace_address"), dict) else {}
        location_parts = [
            str(address.get(key) or "").strip()
            for key in ("municipality", "region", "country")
        ]
        location = ", ".join(part for part in location_parts if part)
        description_obj = item.get("description")
        if isinstance(description_obj, dict):
            description_text = str(description_obj.get("text") or "")
        else:
            description_text = str(description_obj or "")
        occupation_obj = item.get("occupation") if isinstance(item.get("occupation"), dict) else {}
        workplace_obj = item.get("workplace_model") if isinstance(item.get("workplace_model"), dict) else {}
        workplace_label = str(workplace_obj.get("label") or "").lower()
        jobs.append(
            RawJob(
                source="jobtech",
                external_id=str(item.get("id") or url),
                title=job_title,
                company=str(company_obj.get("name") or "").strip(),
                location=location or "Sweden",
                remote=True if "distans" in workplace_label else None,
                url=url,
                tags=tuple(
                    tag
                    for tag in (str(occupation_obj.get("label") or "").strip(),)
                    if tag
                ),
                description=_clip(re.sub(r"\s+", " ", description_text).strip()),
                published_at=str(item.get("publication_date") or "") or None,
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


def fetch_jsearch(
    query: str,
    location: str | None,
    *,
    api_key: str,
    timeout: float,
    limit: int,
) -> list[RawJob]:
    search_query = f"{query} in {location}" if location and location.strip() else query
    payload = _get_json(
        "https://jsearch.p.rapidapi.com/search",
        {
            "query": search_query,
            "page": 1,
            "num_pages": 1,
            "date_posted": "all",
        },
        timeout,
        extra_headers={
            "X-RapidAPI-Key": api_key,
            "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
        },
    )
    jobs: list[RawJob] = []
    for item in (payload.get("data", []) or [])[: max(1, min(limit, 50))]:
        if not isinstance(item, dict):
            continue
        job_title = str(item.get("job_title") or "").strip()
        url = str(item.get("job_apply_link") or item.get("job_google_link") or "").strip()
        if not job_title or not url:
            continue
        location_parts = [
            str(item.get(key) or "").strip()
            for key in ("job_city", "job_state", "job_country")
        ]
        jobs.append(
            RawJob(
                source="jsearch",
                external_id=str(item.get("job_id") or url),
                title=job_title,
                company=str(item.get("employer_name") or "").strip(),
                location=", ".join(part for part in location_parts if part) or "Unspecified",
                remote=item.get("job_is_remote") if isinstance(item.get("job_is_remote"), bool) else None,
                url=url,
                tags=_as_tuple(item.get("job_required_skills"))[:12],
                description=_clip(_strip_html(item.get("job_description"))),
                published_at=str(item.get("job_posted_at_datetime_utc") or "") or None,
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


def _query_tokens(value: str) -> list[str]:
    tokens: list[str] = []
    for raw in re.findall(r"[\w+#./-]+", (value or "").casefold(), flags=re.UNICODE):
        token = raw.strip(".-/")
        if len(token) < 2 or token.isdigit() or token in _QUERY_STOPWORDS:
            continue
        if token not in tokens:
            tokens.append(token)
    return tokens


def _query_signature(value: str) -> tuple[str, ...]:
    tokens = _query_tokens(value)
    if tokens:
        return tuple(sorted(tokens))
    return (re.sub(r"\s+", " ", (value or "").strip()).casefold(),)


def profile_queries(profile_data: dict[str, Any], *, max_queries: int = 4) -> list[str]:
    """Derive up to four distinct job-search queries from the reviewed profile only."""

    profile = profile_data.get("profile") or {}
    candidates: list[str] = []
    headline = str(profile.get("headline") or "").strip()
    skills: list[str] = []
    for row in profile_data.get("skills") or []:
        name = str(row.get("name") or "").strip()
        if name:
            skills.append(name)
    experiences: list[str] = []
    for row in reversed(profile_data.get("experiences") or []):
        title = str(row.get("title") or "").strip()
        if title:
            experiences.append(title)
    if headline:
        candidates.append(headline)
        candidates.extend(skills)
        candidates.extend(experiences)
    else:
        candidates.extend(experiences)
        candidates.extend(skills)
    queries: list[str] = []
    seen: set[tuple[str, ...]] = set()
    for value in candidates:
        cleaned = re.sub(r"\s+", " ", value)[:120].strip()
        if not cleaned:
            continue
        signature = _query_signature(cleaned)
        if signature in seen:
            continue
        seen.add(signature)
        queries.append(cleaned)
        if len(queries) >= max_queries:
            break
    return queries


def _has_token(haystack: str, token: str) -> bool:
    if len(token) <= 4 and token.isascii() and token.isalnum():
        pattern = rf"(?<![a-z0-9+#]){re.escape(token)}(?![a-z0-9+#])"
        return re.search(pattern, haystack) is not None
    return token in haystack


def _relevant_to_query(job: RawJob, query: str) -> bool:
    tokens = _query_tokens(query)
    if not tokens:
        return True
    title = job.title.casefold()
    haystack = " ".join(
        (job.title, job.company, " ".join(job.tags), job.description)
    ).casefold()
    title_hits = sum(1 for token in tokens if _has_token(title, token))
    haystack_hits = sum(1 for token in tokens if _has_token(haystack, token))
    if len(tokens) == 1:
        return haystack_hits >= 1
    if title_hits >= 1 and haystack_hits >= len(tokens):
        return True
    if title_hits >= 2:
        return True
    return False


def _normalize_url(url: str | None) -> str:
    cleaned = (url or "").strip().lower()
    return cleaned.rstrip("/")


def _dedupe(jobs: list[RawJob]) -> list[RawJob]:
    seen_urls: set[str] = set()
    seen_titles: set[tuple[str, str]] = set()
    result: list[RawJob] = []
    for job in jobs:
        url_key = _normalize_url(job.url)
        if not url_key.startswith(("http://", "https://")):
            continue
        title_key = (job.title.casefold().strip(), job.company.casefold().strip())
        if url_key in seen_urls or (title_key != ("", "") and title_key in seen_titles):
            continue
        seen_urls.add(url_key)
        if title_key != ("", ""):
            seen_titles.add(title_key)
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


def _broad_provider_calls(
    *, timeout: float
) -> list[tuple[str, Callable[[], list[RawJob]]]]:
    # Remotive's public feed currently ignores its `search` parameter and
    # returns the same latest listings, so it is fetched once and filtered
    # locally against every query instead of once per query.
    return [
        ("remotive", lambda: fetch_remotive("", timeout=timeout)),
        ("remoteok", lambda: fetch_remoteok(timeout=timeout)),
        ("arbeitnow", lambda: fetch_arbeitnow(timeout=timeout)),
        ("workingnomads", lambda: fetch_workingnomads(timeout=timeout)),
        ("himalayas", lambda: fetch_himalayas(timeout=timeout)),
        ("weworkremotely", lambda: fetch_weworkremotely(timeout=timeout)),
    ]


def _query_provider_calls(
    query: str,
    profile_data: dict[str, Any],
    *,
    timeout: float,
    limit: int,
    location: str | None,
    adzuna_app_id: str | None,
    adzuna_app_key: str | None,
    adzuna_country: str,
    rapidapi_key: str | None,
    include_jobtech: bool = True,
) -> list[tuple[str, Callable[[], list[RawJob]]]]:
    keywords = profile_keywords(profile_data)
    calls: list[tuple[str, Callable[[], list[RawJob]]]] = [
        ("jobicy", lambda: fetch_jobicy(query, keywords, timeout=timeout)),
    ]
    if include_jobtech:
        calls.append(
            ("jobtech", lambda: fetch_jobtech(query, timeout=timeout, limit=JOBTECH_RESULT_LIMIT))
        )
    if adzuna_app_id and adzuna_app_key:
        calls.append(
            (
                "adzuna",
                lambda: fetch_adzuna(
                    query,
                    location,
                    app_id=adzuna_app_id,
                    app_key=adzuna_app_key,
                    country=adzuna_country or "gb",
                    timeout=timeout,
                    limit=limit,
                ),
            )
        )
    if rapidapi_key:
        calls.append(
            (
                "jsearch",
                lambda: fetch_jsearch(
                    query,
                    location,
                    api_key=rapidapi_key,
                    timeout=timeout,
                    limit=limit,
                ),
            )
        )
    return calls


def _provider_sort_key(name: str) -> tuple[int, str]:
    try:
        return (PROVIDER_ORDER.index(name), name)
    except ValueError:
        return (len(PROVIDER_ORDER), name)


def _search_queries(
    profile_data: dict[str, Any],
    queries: list[str],
    *,
    location: str | None = None,
    limit: int = 20,
    timeout: float = 15.0,
    adzuna_app_id: str | None = None,
    adzuna_app_key: str | None = None,
    adzuna_country: str = "gb",
    rapidapi_key: str | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 50))
    tasks: list[tuple[str, str | None, Callable[[], list[RawJob]]]] = []
    for name, call in _broad_provider_calls(timeout=timeout):
        tasks.append((name, None, call))
    for query_index, query in enumerate(queries):
        for name, call in _query_provider_calls(
            query,
            profile_data,
            timeout=timeout,
            limit=limit,
            location=location,
            adzuna_app_id=adzuna_app_id,
            adzuna_app_key=adzuna_app_key,
            adzuna_country=adzuna_country,
            rapidapi_key=rapidapi_key,
            include_jobtech=query_index == 0,
        ):
            tasks.append((name, query, call))

    providers_used: set[str] = set()
    warnings: list[str] = []
    provider_stats: dict[str, dict[str, Any]] = {}
    for name, _query, _call in tasks:
        provider_stats.setdefault(name, {"status": "ok", "fetched": 0, "requests": 0})
    broad_jobs: list[RawJob] = []
    query_jobs: dict[str, list[RawJob]] = {query: [] for query in queries}

    with ThreadPoolExecutor(max_workers=min(12, max(1, len(tasks)))) as pool:
        future_map = {
            pool.submit(call): (name, query) for name, query, call in tasks
        }
        for future in as_completed(future_map):
            name, query = future_map[future]
            stat = provider_stats[name]
            stat["requests"] += 1
            try:
                fetched = future.result()
            except (
                URLError,
                TimeoutError,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                ET.ParseError,
                json.JSONDecodeError,
            ) as exc:
                stat["status"] = "error"
                stat["error"] = f"{type(exc).__name__}: {exc}"[:180]
                warning = f"{name} unavailable"
                if warning not in warnings:
                    warnings.append(warning)
                continue
            stat["fetched"] += len(fetched)
            if fetched:
                providers_used.add(name)
            if query is None:
                broad_jobs.extend(fetched)
            else:
                query_jobs[query].extend(fetched)

    items: list[list[Any]] = []
    url_index: dict[str, int] = {}
    title_index: dict[tuple[str, str], int] = {}

    def add_candidate(job: RawJob, query: str) -> None:
        url_key = _normalize_url(job.url)
        if not url_key.startswith(("http://", "https://")):
            return
        title_key = (job.title.casefold().strip(), job.company.casefold().strip())
        index = url_index.get(url_key)
        if index is None and title_key != ("", ""):
            index = title_index.get(title_key)
        if index is None:
            index = len(items)
            items.append([job, set()])
            if title_key != ("", ""):
                title_index[title_key] = index
        url_index[url_key] = index
        items[index][1].add(query)

    for job in broad_jobs:
        for query in queries:
            if _relevant_to_query(job, query):
                add_candidate(job, query)
    for query in queries:
        for job in query_jobs.get(query, []):
            add_candidate(job, query)

    jobs = [item[0] for item in items]
    ranked = rank_listings(jobs, profile_data)
    query_lookup: dict[str, list[str]] = {}
    for job, matched_queries in items:
        url_key = _normalize_url(job.url)
        title_key = (job.title.casefold().strip(), job.company.casefold().strip())
        ordered_queries = [query for query in queries if query in matched_queries]
        query_lookup[url_key] = ordered_queries
        if title_key != ("", ""):
            query_lookup[f"{title_key[0]}|{title_key[1]}"] = ordered_queries
    for entry in ranked:
        key = _normalize_url(entry.get("url"))
        if key not in query_lookup:
            title_key = f"{str(entry.get('title') or '').casefold().strip()}|{str(entry.get('company') or '').casefold().strip()}"
            key = title_key
        entry["matched_queries"] = query_lookup.get(key, [])

    ordered_providers = sorted(providers_used, key=_provider_sort_key)
    return {
        "providers_used": ordered_providers,
        "configured_providers": sorted(provider_stats, key=_provider_sort_key),
        "provider_stats": {
            name: provider_stats[name]
            for name in sorted(provider_stats, key=_provider_sort_key)
        },
        "warnings": warnings,
        "total_found": len(items),
        "results": ranked[:limit],
    }


def search_web_jobs(
    job_title: str,
    profile_data: dict[str, Any],
    *,
    location: str | None = None,
    limit: int = 20,
    timeout: float = 15.0,
    adzuna_app_id: str | None = None,
    adzuna_app_key: str | None = None,
    adzuna_country: str = "gb",
    rapidapi_key: str | None = None,
) -> dict[str, Any]:
    title = (job_title or "").strip()
    if not title:
        raise ValueError("job_title is required")
    limit = max(1, min(int(limit), 50))
    keywords = profile_keywords(profile_data)
    result = _search_queries(
        profile_data,
        [title],
        location=location,
        limit=limit,
        timeout=timeout,
        adzuna_app_id=adzuna_app_id,
        adzuna_app_key=adzuna_app_key,
        adzuna_country=adzuna_country,
        rapidapi_key=rapidapi_key,
    )
    return {
        "query": {
            "job_title": title,
            "location": (location or "").strip() or None,
            "profile_keywords": keywords,
        },
        "providers_used": result["providers_used"],
        "configured_providers": result["configured_providers"],
        "provider_stats": result["provider_stats"],
        "warnings": result["warnings"],
        "total_found": result["total_found"],
        "results": result["results"],
        "profile_row_version": (profile_data.get("profile") or {}).get("row_version"),
        "pending_claims": int(profile_data.get("pending_claims") or 0),
    }


def search_web_jobs_for_profile(
    profile_data: dict[str, Any],
    *,
    location: str | None = None,
    limit: int = 50,
    timeout: float = 15.0,
    adzuna_app_id: str | None = None,
    adzuna_app_key: str | None = None,
    adzuna_country: str = "gb",
    rapidapi_key: str | None = None,
) -> dict[str, Any]:
    """Search public job sources using queries derived from the reviewed profile."""

    queries = profile_queries(profile_data)
    if not queries:
        raise ValueError(
            "Add or approve a headline, experience title, or skill before automatic job matching"
        )
    limit = max(1, min(int(limit), 50))
    result = _search_queries(
        profile_data,
        queries,
        location=location,
        limit=limit,
        timeout=timeout,
        adzuna_app_id=adzuna_app_id,
        adzuna_app_key=adzuna_app_key,
        adzuna_country=adzuna_country,
        rapidapi_key=rapidapi_key,
    )
    return {
        "queries": queries,
        "query": {
            "job_title": queries[0],
            "location": (location or "").strip() or None,
            "profile_keywords": profile_keywords(profile_data),
        },
        "providers_used": result["providers_used"],
        "configured_providers": result["configured_providers"],
        "provider_stats": result["provider_stats"],
        "warnings": result["warnings"],
        "total_found": result["total_found"],
        "results": result["results"],
        "profile_row_version": (profile_data.get("profile") or {}).get("row_version"),
        "pending_claims": int(profile_data.get("pending_claims") or 0),
    }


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
