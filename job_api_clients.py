"""Bring-Your-Own-Key (BYOK) job aggregator clients for JSearch and Adzuna."""

from datetime import datetime
import requests
from config import REQUEST_TIMEOUT_SECONDS
from job_parser import (
    clean_html_description,
    extract_salary_text,
    sanitize_job_link,
)

JSEARCH_ENDPOINT = "https://jsearch.p.rapidapi.com/search"
ADZUNA_COUNTRIES = ("us", "gb", "ca", "au", "de", "fr", "in")
JSEARCH_DATE_FILTERS = ("all", "today", "3days", "week", "month")
AGGREGATOR_PROVIDERS = (
    "JSearch (RapidAPI - LinkedIn/Indeed/Glassdoor)",
    "Adzuna API (Free Tier)",
)


# Converts an ISO-8601 timestamp into Mon-DD-YYYY format safely.
def _format_iso_date(iso_str):
    """Formats ISO timestamps consistently with scraped postings."""
    cleaned = str(iso_str or "").strip()
    if not cleaned:
        return datetime.now().strftime("%b-%d-%Y")
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return dt.strftime("%b-%d-%Y")
    except ValueError:
        return cleaned[:10]


# Formats numeric salary bounds into a readable compensation string.
def _format_salary_bounds(min_val, max_val, period=""):
    """Builds '$min - $max/period' strings or returns empty string."""
    try:
        low = int(float(min_val)) if min_val else 0
        high = int(float(max_val)) if max_val else 0
    except (TypeError, ValueError):
        return ""
    if not low and not high:
        return ""
    suffix = f"/{period.lower()}" if period else ""
    if low and high and low != high:
        return f"${low:,} - ${high:,}{suffix}"
    amount = low or high
    return f"${amount:,}{suffix}"


# Maps HTTP response errors into secret-safe user-facing messages.
def _map_http_error(status_code):
    """Returns a generic HTTP error message that never exposes API keys."""
    if status_code in (401, 403):
        return (
            "API authentication failed. Check your API key or credentials."
        )
    if status_code == 429:
        return "API rate limit exceeded for your key. Try again later."
    return f"Job API returned HTTP {status_code}."


# Performs an HTTP GET request while ensuring credentials never leak in errors.
def _safe_api_get(url, headers=None, params=None):
    """Executes GET request and returns (json_data, safe_error_message)."""
    try:
        resp = requests.get(
            url,
            headers=headers or {},
            params=params or {},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except requests.Timeout:
        return None, "Job API request timed out. Please try again."
    except requests.RequestException:
        return None, "Could not reach the job search API."

    if resp.status_code >= 400:
        return None, _map_http_error(resp.status_code)

    try:
        return resp.json(), ""
    except ValueError:
        return None, "Job API returned an invalid JSON response."


# Formats a single JSearch posting record into the shared posting schema.
def _normalize_jsearch_item(item):
    """Converts one JSearch JSON item into a standardized posting dict."""
    title = str(item.get("job_title", "")).strip()
    company = str(item.get("employer_name", "")).strip()
    if not title or not company:
        return None

    desc = clean_html_description(item.get("job_description", ""))
    salary = str(item.get("job_salary_string") or "").strip()
    if not salary:
        salary = _format_salary_bounds(
            item.get("job_min_salary"),
            item.get("job_max_salary"),
            str(item.get("job_salary_period") or ""),
        )
    if not salary:
        salary = extract_salary_text(desc)

    location = str(item.get("job_location") or "").strip()
    if not location:
        parts = [item.get("job_city", ""), item.get("job_state", "")]
        location = ", ".join(str(p).strip() for p in parts if p)
    if item.get("job_is_remote") and "remote" not in location.lower():
        location = f"{location} (Remote)".strip() if location else "Remote"

    publisher = str(item.get("job_publisher") or "Aggregator").strip()
    return {
        "company": company,
        "title": title,
        "salary": salary,
        "location": location,
        "description": desc,
        "date_added": _format_iso_date(item.get("job_posted_at_datetime_utc")),
        "link": sanitize_job_link("https://", item.get("job_apply_link")),
        "source_url": f"JSearch ({publisher})",
    }


# Queries the JSearch RapidAPI endpoint using a user-supplied RapidAPI key.
def _search_jsearch(query, location, credentials, options):
    """Searches JSearch (Google for Jobs) with user's X-RapidAPI-Key."""
    api_key = str(credentials.get("rapidapi_key", "")).strip()
    if not api_key:
        return [], "Please enter your RapidAPI key for JSearch."

    full_query = f"{query} in {location}".strip() if location else query
    params = {
        "query": full_query,
        "page": "1",
        "num_pages": "1",
    }
    date_posted = str(options.get("date_posted", "all")).strip().lower()
    if date_posted in JSEARCH_DATE_FILTERS and date_posted != "all":
        params["date_posted"] = date_posted
    if options.get("internships_only"):
        params["employment_types"] = "INTERN"
    if options.get("remote_only"):
        params["remote_jobs_only"] = "true"

    headers = {
        "X-RapidAPI-Key": api_key,
        "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
    }
    payload, err = _safe_api_get(
        JSEARCH_ENDPOINT, headers=headers, params=params
    )
    if err:
        return [], err
    if not isinstance(payload, dict):
        return [], "Unexpected response format from JSearch API."

    jobs = []
    for item in payload.get("data", []) or []:
        if not isinstance(item, dict):
            continue
        parsed = _normalize_jsearch_item(item)
        if parsed:
            jobs.append(parsed)
    return jobs, ""


# Formats a single Adzuna posting record into the shared posting schema.
def _normalize_adzuna_item(item):
    """Converts one Adzuna API job object into a standardized posting dict."""
    title = clean_html_description(item.get("title", ""))
    comp_obj = item.get("company") or {}
    company = (
        str(comp_obj.get("display_name", "")).strip()
        if isinstance(comp_obj, dict)
        else ""
    )
    if not title or not company:
        return None

    desc = clean_html_description(item.get("description", ""))
    salary = _format_salary_bounds(
        item.get("salary_min"), item.get("salary_max"), "year"
    )
    if not salary:
        salary = extract_salary_text(desc)

    loc_obj = item.get("location") or {}
    location = (
        str(loc_obj.get("display_name", "")).strip()
        if isinstance(loc_obj, dict)
        else ""
    )
    return {
        "company": company,
        "title": title,
        "salary": salary,
        "location": location,
        "description": desc,
        "date_added": _format_iso_date(item.get("created")),
        "link": sanitize_job_link("https://", item.get("redirect_url")),
        "source_url": "Adzuna API",
    }


# Queries Adzuna Jobs API v1 using user-supplied app_id and app_key.
def _search_adzuna(query, location, credentials, options):
    """Searches Adzuna API v1 with user's App ID and App Key."""
    app_id = str(credentials.get("adzuna_app_id", "")).strip()
    app_key = str(credentials.get("adzuna_app_key", "")).strip()
    if not app_id or not app_key:
        return [], "Please enter both your Adzuna App ID and App Key."

    country = str(options.get("country", "us")).strip().lower()
    if country not in ADZUNA_COUNTRIES:
        country = "us"

    endpoint = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1"
    params = {
        "app_id": app_id,
        "app_key": app_key,
        "results_per_page": 25,
        "what": query,
    }
    if location:
        params["where"] = location

    payload, err = _safe_api_get(endpoint, params=params)
    if err:
        return [], err
    if not isinstance(payload, dict):
        return [], "Unexpected response format from Adzuna API."

    jobs = []
    for item in payload.get("results", []) or []:
        if not isinstance(item, dict):
            continue
        parsed = _normalize_adzuna_item(item)
        if parsed:
            jobs.append(parsed)
    return jobs, ""


_PROVIDER_DISPATCH = {
    "jsearch": _search_jsearch,
    "adzuna": _search_adzuna,
}


# Resolves UI provider label to canonical dispatcher key.
def _resolve_provider_key(provider):
    """Maps UI label or short provider name to 'jsearch' or 'adzuna'."""
    lowered = str(provider or "").strip().lower()
    if "adzuna" in lowered:
        return "adzuna"
    if "jsearch" in lowered or "rapidapi" in lowered:
        return "jsearch"
    return ""


# Searches an official job aggregator API using visitor-supplied keys.
def search_job_aggregator(
    provider, query, location="", credentials=None, options=None
):
    """Queries JSearch or Adzuna safely and returns (jobs, error_message)."""
    cleaned_query = str(query or "").strip()
    if not cleaned_query:
        return [], "Please enter a job search query."

    key = _resolve_provider_key(provider)
    handler = _PROVIDER_DISPATCH.get(key)
    if not handler:
        return [], "Unsupported job search provider selected."

    return handler(
        cleaned_query,
        str(location or "").strip(),
        credentials or {},
        options or {},
    )
