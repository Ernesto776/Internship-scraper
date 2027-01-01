"""Application status tracking and CSV export/import persistence."""

from datetime import datetime
import io
import pandas as pd
from config import (
    APPLICATION_STATUSES,
    MAX_DESCRIPTION_CHARS,
    MAX_IMPORT_CSV_BYTES,
)
from job_parser import sanitize_job_link

POSTING_COLUMNS = [
    "company",
    "title",
    "salary",
    "location",
    "status",
    "notes",
    "description",
    "date_added",
    "link",
    "source_url",
    "scraped_at",
]
_STATUS_LOOKUP = {status.lower(): status for status in APPLICATION_STATUSES}


# Normalizes an application status value against supported labels.
def normalize_status(value):
    """Returns a canonical status from APPLICATION_STATUSES or 'New'."""
    cleaned = str(value or "").strip().lower()
    return _STATUS_LOOKUP.get(cleaned, "New")


# Builds a normalized deduplication and matching key for a posting record.
def posting_identity_key(job):
    """Creates a case-insensitive (company, title, location) tuple."""
    return (
        str(job.get("company", "")).strip().lower(),
        str(job.get("title", "")).strip().lower(),
        str(job.get("location", "")).strip().lower(),
    )


# Converts a posting list into a normalized DataFrame with tracker defaults.
def build_postings_dataframe(postings):
    """Creates a DataFrame containing all normalized tracker columns."""
    if not postings:
        return pd.DataFrame(columns=POSTING_COLUMNS)
    df = pd.DataFrame(postings)
    for col in POSTING_COLUMNS:
        if col not in df.columns:
            df[col] = "New" if col == "status" else ""
    df["status"] = df["status"].apply(normalize_status)
    df["notes"] = df["notes"].fillna("").astype(str)
    return df[POSTING_COLUMNS]


# Applies status and notes edits from an edited UI table onto full postings.
def apply_tracker_updates(postings, edited_df):
    """Syncs edited status/notes into postings, keeping hidden rows intact."""
    if not postings or edited_df is None or edited_df.empty:
        return postings, []

    edits_by_key = {}
    for _, row in edited_df.iterrows():
        key = posting_identity_key(row)
        edits_by_key[key] = (
            normalize_status(row.get("status", "New")),
            str(row.get("notes", "") or "").strip(),
        )

    updated = []
    changed = []
    for job in postings:
        item = dict(job)
        key = posting_identity_key(item)
        if key not in edits_by_key:
            updated.append(item)
            continue
        new_status, new_notes = edits_by_key[key]
        cur_status = normalize_status(item.get("status", "New"))
        cur_notes = str(item.get("notes", "") or "").strip()
        if cur_status != new_status or cur_notes != new_notes:
            item["status"] = new_status
            item["notes"] = new_notes
            changed.append(item)
        updated.append(item)

    return updated, changed


# Serializes tracked postings to UTF-8 CSV bytes for local persistence.
def export_postings_csv(postings):
    """Exports postings with statuses and notes as UTF-8 CSV bytes."""
    df = build_postings_dataframe(postings)
    return df.to_csv(index=False).encode("utf-8")


# Normalizes one imported CSV row dictionary into a safe posting record.
def _normalize_imported_row(row, timestamp):
    """Validates and sanitizes a single CSV row dict, or returns None."""
    company = str(row.get("company", "")).strip()
    title = str(row.get("title", "")).strip()
    if not company or not title:
        return None
    return {
        "company": company,
        "title": title,
        "salary": str(row.get("salary", "")).strip(),
        "location": str(row.get("location", "")).strip(),
        "status": normalize_status(row.get("status", "New")),
        "notes": str(row.get("notes", "")).strip(),
        "description": str(row.get("description", "")).strip()[
            :MAX_DESCRIPTION_CHARS
        ],
        "date_added": str(row.get("date_added", "")).strip(),
        "link": sanitize_job_link("https://", row.get("link", "#")),
        "source_url": str(row.get("source_url", "Imported CSV")).strip(),
        "scraped_at": str(row.get("scraped_at", "")).strip() or timestamp,
    }


# Merges imported CSV postings into existing session records safely.
def _merge_imported_rows(existing_postings, imported_rows):
    """Updates matching keys and appends new imported postings."""
    by_key = {}
    merged = []
    for job in existing_postings:
        copy = dict(job)
        key = posting_identity_key(copy)
        by_key[key] = len(merged)
        merged.append(copy)

    added_count = 0
    updated_count = 0
    for row in imported_rows:
        key = posting_identity_key(row)
        if key in by_key:
            target = merged[by_key[key]]
            target["status"] = row["status"]
            target["notes"] = row["notes"]
            updated_count += 1
        else:
            by_key[key] = len(merged)
            merged.append(row)
            added_count += 1

    return merged, added_count, updated_count


# Parses and validates an uploaded CSV file and merges it into postings.
def import_postings_csv(raw_bytes, existing_postings):
    """Imports saved tracker CSV bytes into session postings."""
    if not raw_bytes:
        return existing_postings, 0, 0, "Uploaded CSV file is empty."
    if len(raw_bytes) > MAX_IMPORT_CSV_BYTES:
        return (
            existing_postings,
            0,
            0,
            f"CSV exceeds {MAX_IMPORT_CSV_BYTES} byte limit.",
        )

    try:
        df = pd.read_csv(
            io.BytesIO(raw_bytes), dtype=str, keep_default_na=False
        )
    except Exception as exc:
        return existing_postings, 0, 0, f"Could not parse CSV: {exc}"

    df.columns = [str(col).strip().lower() for col in df.columns]
    if "company" not in df.columns or "title" not in df.columns:
        return (
            existing_postings,
            0,
            0,
            "CSV must include 'company' and 'title' columns.",
        )

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    imported_rows = []
    for _, row in df.iterrows():
        entry = _normalize_imported_row(row, timestamp)
        if entry:
            imported_rows.append(entry)

    if not imported_rows:
        return existing_postings, 0, 0, "No valid posting rows found in CSV."

    merged, added_count, updated_count = _merge_imported_rows(
        existing_postings, imported_rows
    )
    return merged, added_count, updated_count, ""


# Summarizes active application counts from the postings DataFrame.
def summarize_tracker_counts(df):
    """Returns counts of applied and active-pipeline postings."""
    if df.empty or "status" not in df.columns:
        return {"applied": 0, "active": 0}
    statuses = df["status"].apply(normalize_status)
    applied = int((statuses == "Applied").sum())
    active = int(
        statuses.isin(["Saved", "Applied", "Interview", "Offer"]).sum()
    )
    return {"applied": applied, "active": active}
