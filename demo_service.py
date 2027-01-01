"""Backend business logic for the ephemeral public demo mode."""

from datetime import datetime
import re
import time
import pandas as pd
from ats_adapters import detect_gated_job_platform
from config import (
    ALERT_COOLDOWN_SECONDS,
    SCRAPE_COOLDOWN_SECONDS,
    get_app_base_url,
)
from db import fetch_postings_readonly, has_database_config
from email_verifier import (
    check_send_limit,
    issue_verification_challenge,
    record_send_timestamp,
)
from job_api_clients import search_job_aggregator
from Scraper import (
    fetch_postings,
    send_email_alert_with_status,
    send_verification_email_with_status,
)
from tracker_service import (
    POSTING_COLUMNS,
    build_postings_dataframe,
    normalize_status,
    posting_identity_key,
)
from url_guard import validate_public_url

SMTP_ERROR_MESSAGES = {
    "missing_config": (
        "Email service is not configured. Check ALERT_EMAIL and "
        "ALERT_PASSWORD in Secrets or .env."
    ),
    "invalid_sender": "Configured sender email address is invalid.",
    "auth_failed": (
        "SMTP authentication failed. Confirm ALERT_EMAIL and a valid "
        "16-character Gmail App Password."
    ),
    "connection_failed": "Could not connect to the SMTP server.",
    "smtp_error": "Email server rejected the delivery request.",
    "invalid_recipient": "Please enter a valid recipient email address.",
}


# Normalizes bool or (bool, reason) return values from email senders.
def _unpack_send_result(result, fallback_message):
    """Returns (sent_ok, safe_error_message) from a sender call."""
    if isinstance(result, tuple):
        sent, reason = result
        if sent:
            return True, ""
        return False, SMTP_ERROR_MESSAGES.get(reason, fallback_message)
    if result:
        return True, ""
    return False, fallback_message


# Loads initial postings read-only from DB when configured, else empty.
def get_initial_demo_postings():
    """Returns initial postings for demo startup without DB writes."""
    if has_database_config():
        rows = fetch_postings_readonly()
        if rows:
            return rows
    return []


# Parses newline- or comma-separated URLs into a deduplicated list.
def parse_url_lines(raw_text):
    """Splits and normalizes unique non-empty URL strings."""
    if not raw_text:
        return []
    seen = set()
    urls = []
    for item in raw_text.replace("\n", ",").split(","):
        cleaned = item.strip()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        urls.append(cleaned)
    return urls


# Enforces a per-session cooldown between live scrape or alert actions.
def check_cooldown(
    last_action_ts, now_ts=None, cooldown=SCRAPE_COOLDOWN_SECONDS
):
    """Returns (allowed, seconds_remaining) for rate-limiting actions."""
    if not last_action_ts:
        return True, 0
    current = now_ts if now_ts is not None else time.time()
    elapsed = current - float(last_action_ts)
    if elapsed >= cooldown:
        return True, 0
    remaining = max(1, int(cooldown - elapsed + 0.999))
    return False, remaining


# Merges newly scraped postings into session records without duplicates.
def merge_unique_postings(existing, incoming):
    """Prepends unseen postings and returns (merged, added_count, new_rows)."""
    seen = {posting_identity_key(job) for job in existing}
    new_items = []
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for job in incoming:
        key = posting_identity_key(job)
        if key in seen:
            continue
        seen.add(key)
        entry = dict(job)
        entry.setdefault("scraped_at", timestamp)
        entry.setdefault("status", "New")
        entry.setdefault("notes", "")
        new_items.append(entry)

    return new_items + list(existing), len(new_items), new_items


# Validates and scrapes one or more URLs into ephemeral session state.
def scrape_demo_urls(raw_urls, existing_postings, fetch_fn=fetch_postings):
    """Scrapes validated public URLs without touching DB or SMTP."""
    urls = parse_url_lines(raw_urls)
    if not urls:
        return existing_postings, 0, [], ["Please enter at least one URL."]

    collected = []
    notices = []

    for url in urls:
        is_valid, err = validate_public_url(url)
        if not is_valid:
            notices.append(f"Blocked '{url}': {err}")
            continue
        gated_notice = detect_gated_job_platform(url)
        if gated_notice:
            notices.append(gated_notice)
            continue
        rows = fetch_fn(url, validate_url=True)
        if not rows:
            notices.append(
                f"No postings found at '{url}'. Supports GitHub "
                "repos, Greenhouse, Lever, Ashby, JSON-LD, and HTML tables."
            )
            continue
        collected.extend(rows)

    merged, added_count, new_rows = merge_unique_postings(
        existing_postings, collected
    )
    return merged, added_count, new_rows, notices


# Converts posting dicts into a consistently structured DataFrame.
def postings_to_dataframe(postings):
    """Builds a normalized DataFrame from session posting dicts."""
    return build_postings_dataframe(postings)


# Returns dropdown options for filtering postings by source website.
def get_source_options(df):
    """Extracts unique non-empty source site labels for UI filtering."""
    if df.empty or "source_url" not in df.columns:
        return ["All Sites"]
    sources = sorted(
        {str(val).strip() for val in df["source_url"] if str(val).strip()}
    )
    return ["All Sites"] + sources


_INTERN_TITLE_RE = re.compile(
    r"\b(?:intern|internship|internships|co-?op)\b", re.IGNORECASE
)


# Splits comma- or newline-separated keywords into lowercase unique terms.
def parse_keyword_list(raw_keywords):
    """Normalizes user-entered keyword filters into a unique list."""
    if not raw_keywords:
        return []
    seen = set()
    terms = []
    for token in str(raw_keywords).replace("\n", ",").split(","):
        cleaned = token.strip().lower()
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        terms.append(cleaned)
    return terms


# Joins searchable columns into one lowercased text Series per row.
def _combined_search_series(df, columns):
    """Builds concatenated lowercase text across specified DataFrame cols."""
    combined = pd.Series("", index=df.index)
    for col in columns:
        if col in df.columns:
            combined = combined + " " + df[col].fillna("").astype(str)
    return combined.str.lower()


# Filters rows by comma-separated included keywords across full text.
def _apply_included_keywords(df, keywords, match_all):
    """Keeps rows containing any (or all) included keywords."""
    if not keywords or df.empty:
        return df
    haystack = _combined_search_series(
        df,
        [
            "company",
            "title",
            "salary",
            "location",
            "notes",
            "description",
            "source_url",
        ],
    )
    mask = pd.Series(match_all, index=df.index)
    for term in keywords:
        hit = haystack.str.contains(term, regex=False)
        mask = (mask & hit) if match_all else (mask | hit)
    return df[mask]


# Filters out rows whose job title contains any excluded keyword.
def _apply_excluded_titles(df, excluded_keywords):
    """Removes rows whose title matches any excluded term."""
    if not excluded_keywords or df.empty or "title" not in df.columns:
        return df
    titles = df["title"].fillna("").astype(str).str.lower()
    excluded_mask = pd.Series(False, index=df.index)
    for term in excluded_keywords:
        excluded_mask = excluded_mask | titles.str.contains(term, regex=False)
    return df[~excluded_mask]


# Filters the postings DataFrame by keywords, site, status, and intern role.
def filter_postings_df(
    df,
    query="",
    source_filter="All Sites",
    status_filter="All Statuses",
    hide_applied=False,
    internships_only=False,
    included_keywords="",
    excluded_keywords="",
    match_all_keywords=False,
):
    """Filters postings by search query, keywords, site, and status."""
    if df.empty:
        return df

    filtered = df
    if source_filter and source_filter != "All Sites":
        filtered = filtered[filtered["source_url"] == source_filter]

    if status_filter and status_filter != "All Statuses":
        statuses = filtered["status"].apply(normalize_status)
        filtered = filtered[statuses == status_filter]

    if hide_applied and "status" in filtered.columns:
        statuses = filtered["status"].apply(normalize_status)
        filtered = filtered[~statuses.isin(["Applied", "Rejected"])]

    if internships_only and "title" in filtered.columns:
        titles = filtered["title"].fillna("").astype(str)
        filtered = filtered[titles.str.contains(_INTERN_TITLE_RE)]

    inc_terms = parse_keyword_list(included_keywords)
    filtered = _apply_included_keywords(
        filtered, inc_terms, match_all_keywords
    )
    exc_terms = parse_keyword_list(excluded_keywords)
    filtered = _apply_excluded_titles(filtered, exc_terms)

    cleaned_query = (query or "").strip().lower()
    if not cleaned_query or filtered.empty:
        return filtered

    haystack = _combined_search_series(
        filtered,
        [
            "company",
            "title",
            "salary",
            "location",
            "notes",
            "description",
            "source_url",
        ],
    )
    return filtered[haystack.str.contains(cleaned_query, regex=False)]


# Issues a verification challenge and emails both 6-digit code and link.
def request_email_verification(
    email, send_fn=send_verification_email_with_status, base_url=None
):
    """Validates rate limits, sends verification email, returns challenge."""
    allowed, _wait, limit_msg = check_send_limit(email)
    if not allowed:
        return False, None, limit_msg

    resolved_base = (
        get_app_base_url() if base_url is None else base_url
    )
    try:
        challenge, code, verify_url = issue_verification_challenge(
            email, base_url=resolved_base
        )
    except ValueError as exc:
        return False, None, str(exc)

    result = send_fn(challenge["email"], code, verify_url=verify_url)
    sent, err_msg = _unpack_send_result(
        result,
        "Failed to send verification email. Check SMTP configuration.",
    )
    if not sent:
        return False, None, err_msg

    record_send_timestamp(challenge["email"])
    return True, challenge, (
        f"Verification email sent to {challenge['email']}! "
        "Enter the 6-digit code or click the link in your email."
    )


# Sends internship alerts to a verified session email with cooldown checks.
def send_verified_demo_alert(
    postings,
    verified_email,
    last_alert_ts=0.0,
    alert_fn=send_email_alert_with_status,
):
    """Sends alert email for postings to a verified address if allowed."""
    if not verified_email:
        return False, last_alert_ts, "Verify your email first to send alerts."
    if not postings:
        return False, last_alert_ts, "No postings available to send."

    allowed, remaining = check_cooldown(
        last_alert_ts, cooldown=ALERT_COOLDOWN_SECONDS
    )
    if not allowed:
        return False, last_alert_ts, (
            f"Please wait {remaining}s before sending another alert email."
        )

    result = alert_fn(postings, recipient=verified_email, verified=True)
    sent, err_msg = _unpack_send_result(result, "Could not send alert email.")
    if not sent:
        return False, last_alert_ts, err_msg

    return True, time.time(), (
        f"Sent {len(postings)} posting(s) to {verified_email}!"
    )


# Searches official job aggregator APIs with user-supplied API keys.
def search_aggregator_jobs(
    provider,
    query,
    location,
    credentials,
    existing_postings,
    options=None,
    search_fn=search_job_aggregator,
):
    """Queries JSearch/Adzuna via BYO key and merges results in memory."""
    rows, err = search_fn(
        provider,
        query,
        location=location,
        credentials=credentials,
        options=options,
    )
    if err:
        return existing_postings, 0, [], err
    if not rows:
        return existing_postings, 0, [], (
            "No postings matched that API query. Try broader keywords."
        )
    merged, added_count, new_rows = merge_unique_postings(
        existing_postings, rows
    )
    return merged, added_count, new_rows, ""
