"""Public ATS board adapters for Greenhouse, Lever, and Ashby."""

from datetime import datetime, timezone
import json
import re
from urllib.parse import parse_qs, urlparse
from bs4 import BeautifulSoup
from config import MAX_DESCRIPTION_CHARS
from job_parser import (
    clean_html_description,
    extract_salary_text,
    sanitize_job_link,
)

_GREENHOUSE_HOSTS = {
    "boards.greenhouse.io",
    "job-boards.greenhouse.io",
    "boards.eu.greenhouse.io",
    "job-boards.eu.greenhouse.io",
}
_LEVER_HOSTS = {"jobs.lever.co", "jobs.eu.lever.co"}
_ASHBY_HOSTS = {"jobs.ashbyhq.com"}
_GATED_PLATFORM_DOMAINS = (
    ("joinhandshake.com", "Handshake"),
    ("linkedin.com", "LinkedIn"),
    ("indeed.com", "Indeed"),
    ("glassdoor.com", "Glassdoor"),
)
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_EMBED_GH_API_RE = re.compile(
    r"https?://boards-api(?:\.eu)?\.greenhouse\.io/v1/boards/"
    r"([A-Za-z0-9._-]+)/jobs"
)


# Formats a readable company display name from a board slug.
def _slug_to_company(slug):
    """Converts a board slug like 'my-company' into 'My Company'."""
    cleaned = str(slug or "").replace("-", " ").replace("_", " ").strip()
    return cleaned.title() if cleaned else "Unknown Company"


# Detects login-gated or anti-bot protected job boards and explains limits.
def detect_gated_job_platform(url):
    """Returns a user-facing notice for Handshake/LinkedIn/Indeed/Glassdoor."""
    host = (urlparse((url or "").strip()).hostname or "").lower()
    if not host:
        return ""
    for domain, label in _GATED_PLATFORM_DOMAINS:
        if host != domain and not host.endswith(f".{domain}"):
            continue
        if domain == "joinhandshake.com":
            return (
                f"{label} requires university SSO login and cannot be "
                "scraped directly from a public server."
            )
        return (
            f"{label} blocks unauthenticated scraping. Use 'Job Aggregator "
            "Search (BYO API Key)' in the sidebar with your own JSearch "
            "(RapidAPI) or Adzuna key instead."
        )
    return ""


# Builds Greenhouse board descriptor from a parsed URL.
def _match_greenhouse_url(parsed):
    """Detects Greenhouse board tokens and builds API endpoints."""
    host = (parsed.hostname or "").lower()
    if host not in _GREENHOUSE_HOSTS:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    query_for = parse_qs(parsed.query).get("for", [])
    token = query_for[0].strip() if query_for else ""
    if not token and parts and parts[0].lower() != "embed":
        token = parts[0].strip()
    if not token or not _TOKEN_RE.match(token):
        return None

    api_host = (
        "boards-api.eu.greenhouse.io"
        if ".eu." in host
        else "boards-api.greenhouse.io"
    )
    base_api = f"https://{api_host}/v1/boards/{token}/jobs"
    return {
        "ats_type": "greenhouse",
        "api_url": f"{base_api}?content=true",
        "fallback_url": base_api,
        "company": _slug_to_company(token),
    }


# Builds Lever board descriptor from a parsed URL.
def _match_lever_url(parsed):
    """Detects Lever company slugs and builds postings API URL."""
    host = (parsed.hostname or "").lower()
    if host not in _LEVER_HOSTS:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if not parts or not _TOKEN_RE.match(parts[0]):
        return None
    slug = parts[0].strip()
    api_host = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
    return {
        "ats_type": "lever",
        "api_url": f"https://{api_host}/v0/postings/{slug}?mode=json",
        "fallback_url": "",
        "company": _slug_to_company(slug),
    }


# Builds Ashby board descriptor from a parsed URL.
def _match_ashby_url(parsed):
    """Detects Ashby board names and builds job-board API URL."""
    host = (parsed.hostname or "").lower()
    if host not in _ASHBY_HOSTS:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if not parts or not _TOKEN_RE.match(parts[0]):
        return None
    board = parts[0].strip()
    return {
        "ats_type": "ashby",
        "api_url": (
            f"https://api.ashbyhq.com/posting-api/job-board/{board}"
            "?includeCompensation=true"
        ),
        "fallback_url": "",
        "company": _slug_to_company(board),
    }


# Matches a single URL string against supported ATS URL patterns.
def _match_any_ats_url(raw_url):
    """Returns ATS board descriptor for a single candidate URL, or None."""
    parsed = urlparse(str(raw_url or "").strip())
    for matcher in (_match_greenhouse_url, _match_lever_url, _match_ashby_url):
        found = matcher(parsed)
        if found:
            return found
    return None


# Scans custom career page HTML for embedded Greenhouse/Lever/Ashby boards.
def _scan_html_for_ats(html_text):
    """Finds embedded ATS board URLs inside custom company career pages."""
    if not html_text:
        return None
    api_match = _EMBED_GH_API_RE.search(html_text)
    if api_match:
        token = api_match.group(1)
        return _match_greenhouse_url(
            urlparse(f"https://boards.greenhouse.io/{token}")
        )

    soup = BeautifulSoup(html_text, "html.parser")
    for tag in soup.find_all(["iframe", "a", "script"]):
        raw = tag.get("src") or tag.get("href") or ""
        found = _match_any_ats_url(raw) if raw else None
        if found:
            return found
    return None


# Detects direct or embedded Greenhouse, Lever, or Ashby job boards.
def detect_ats_board(url, html_text=""):
    """Returns board metadata dict for supported ATS boards, else None."""
    direct = _match_any_ats_url(url)
    if direct:
        return direct
    if html_text:
        return _scan_html_for_ats(html_text)
    return None


# Formats an ISO-8601 date string into Mon-DD-YYYY format.
def _format_iso_date(iso_str):
    """Converts an ISO timestamp into %b-%d-%Y or falls back safely."""
    cleaned = str(iso_str or "").strip()
    if not cleaned:
        return datetime.now().strftime("%b-%d-%Y")
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return parsed.strftime("%b-%d-%Y")
    except ValueError:
        return cleaned[:10]


# Formats a Unix millisecond timestamp into Mon-DD-YYYY format.
def _format_epoch_ms(ms_val):
    """Converts epoch milliseconds into %b-%d-%Y format."""
    if not ms_val:
        return datetime.now().strftime("%b-%d-%Y")
    try:
        dt = datetime.fromtimestamp(float(ms_val) / 1000.0, tz=timezone.utc)
        return dt.strftime("%b-%d-%Y")
    except Exception:
        return datetime.now().strftime("%b-%d-%Y")


# Caps plain-text job descriptions to MAX_DESCRIPTION_CHARS.
def _trim_plain_text(text):
    """Normalizes whitespace and caps text at MAX_DESCRIPTION_CHARS."""
    normalized = " ".join(str(text or "").split())
    if len(normalized) <= MAX_DESCRIPTION_CHARS:
        return normalized
    return normalized[:MAX_DESCRIPTION_CHARS].rstrip()


# Parses Greenhouse boards-api JSON into normalized posting dicts.
def _parse_greenhouse_jobs(payload, source_url, company_fallback):
    """Normalizes Greenhouse API JSON response into posting dicts."""
    if not isinstance(payload, dict):
        return []
    jobs = []
    for item in payload.get("jobs", []):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        loc_obj = item.get("location") or {}
        location = (
            str(loc_obj.get("name", "")).strip()
            if isinstance(loc_obj, dict)
            else ""
        )
        desc = clean_html_description(item.get("content", ""))
        company = str(item.get("company_name") or company_fallback).strip()
        date_src = item.get("first_published") or item.get("updated_at")
        jobs.append({
            "company": company,
            "title": title,
            "salary": extract_salary_text(desc),
            "location": location,
            "description": desc,
            "date_added": _format_iso_date(date_src),
            "link": sanitize_job_link(source_url, item.get("absolute_url")),
            "source_url": source_url,
        })
    return jobs


# Extracts Lever salaryRange dict or inline description compensation.
def _extract_lever_salary(item, description):
    """Formats Lever salaryRange metadata or scans description text."""
    sal_range = item.get("salaryRange")
    if isinstance(sal_range, dict):
        min_v = sal_range.get("min")
        max_v = sal_range.get("max")
        currency = str(sal_range.get("currency", "USD") or "USD").upper()
        symbol = "$" if currency == "USD" else f"{currency} "
        interval = str(sal_range.get("interval", "")).lower()
        suffix = f"/{interval}" if interval else ""
        if min_v and max_v:
            return f"{symbol}{min_v} - {symbol}{max_v}{suffix}"
    return extract_salary_text(description)


# Joins Lever's plain-text description and list sections.
def _extract_lever_description(item):
    """Builds unified plain-text description from Lever posting fields."""
    parts = [
        item.get("openingPlain", ""),
        item.get("descriptionPlain", ""),
        item.get("descriptionBodyPlain", ""),
    ]
    for lst in item.get("lists", []) or []:
        if isinstance(lst, dict):
            parts.append(lst.get("text", ""))
            parts.append(clean_html_description(lst.get("content", "")))
    parts.append(item.get("additionalPlain", ""))
    return _trim_plain_text(" ".join(str(p) for p in parts if p))


# Parses Lever v0 postings JSON into normalized posting dicts.
def _parse_lever_jobs(payload, source_url, company_fallback):
    """Normalizes Lever API JSON list into posting dicts."""
    if not isinstance(payload, list):
        return []
    jobs = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        title = str(item.get("text", "")).strip()
        if not title:
            continue
        cats = item.get("categories") or {}
        location = str(
            cats.get("location") or item.get("workplaceType") or ""
        ).strip()
        desc = _extract_lever_description(item)
        raw_link = item.get("hostedUrl") or item.get("applyUrl") or "#"
        jobs.append({
            "company": company_fallback,
            "title": title,
            "salary": _extract_lever_salary(item, desc),
            "location": location,
            "description": desc,
            "date_added": _format_epoch_ms(item.get("createdAt")),
            "link": sanitize_job_link(source_url, raw_link),
            "source_url": source_url,
        })
    return jobs


# Extracts Ashby compensation summary or inline description salary.
def _extract_ashby_salary(item, description):
    """Reads Ashby compensation object or falls back to text extraction."""
    comp = item.get("compensation")
    if isinstance(comp, dict):
        summary = (
            comp.get("scrapeableCompensationSalarySummary")
            or comp.get("compensationTierSummary")
            or ""
        )
        cleaned = str(summary).strip()
        if cleaned:
            return cleaned
    return extract_salary_text(description)


# Parses Ashby posting-api JSON into normalized posting dicts.
def _parse_ashby_jobs(payload, source_url, company_fallback):
    """Normalizes Ashby API JSON response into posting dicts."""
    if not isinstance(payload, dict):
        return []
    jobs = []
    for item in payload.get("jobs", []):
        if not isinstance(item, dict):
            continue
        if item.get("isListed") is False:
            continue
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        location = str(item.get("location", "")).strip()
        if item.get("isRemote") and "remote" not in location.lower():
            location = f"{location} (Remote)".strip() if location else "Remote"
        desc = _trim_plain_text(item.get("descriptionPlain", ""))
        raw_link = item.get("jobUrl") or item.get("applyUrl") or "#"
        jobs.append({
            "company": company_fallback,
            "title": title,
            "salary": _extract_ashby_salary(item, desc),
            "location": location,
            "description": desc,
            "date_added": _format_iso_date(item.get("publishedAt")),
            "link": sanitize_job_link(source_url, raw_link),
            "source_url": source_url,
        })
    return jobs


_ATS_PARSERS = {
    "greenhouse": _parse_greenhouse_jobs,
    "lever": _parse_lever_jobs,
    "ashby": _parse_ashby_jobs,
}


# Parses JSON response text from a supported ATS API endpoint.
def parse_ats_response(
    ats_type, raw_json, source_url, company_fallback="Unknown Company"
):
    """Dispatches raw ATS JSON payload to its normalized parser."""
    parser = _ATS_PARSERS.get(ats_type)
    if not parser or not raw_json:
        return []
    try:
        payload = json.loads(raw_json)
    except Exception:
        return []
    return parser(payload, source_url, company_fallback)
