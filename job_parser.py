"""HTML, Markdown, and GitHub README parser for internship job boards."""

import html
import json
import re
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from config import MAX_DESCRIPTION_CHARS
from db import parse_posted_date

_GITHUB_HOSTS = {"github.com", "www.github.com"}
_NON_REPO_PREFIXES = {
    "explore",
    "login",
    "marketplace",
    "organizations",
    "search",
    "settings",
    "sponsors",
    "topics",
}
_HEADER_ALIASES = {
    "company": ("company", "organization", "employer", "firm", "name"),
    "title": ("role", "title", "position", "job", "internship", "opening"),
    "location": ("location", "locations", "city", "office", "place"),
    "salary": (
        "salary",
        "compensation",
        "pay",
        "stipend",
        "wage",
        "rate",
        "hourly",
    ),
    "date_added": (
        "age",
        "date",
        "posted",
        "date added",
        "date posted",
        "time",
    ),
    "link": ("application", "apply", "link", "url"),
}
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
_SALARY_RE = re.compile(
    r"[\$\u20ac\u00a3]\s?\d[\d,]*(?:\.\d+)?\s*(?:[kK])?"
    r"(?:\s*(?:-|to|\u2013|\u2014)\s*[\$\u20ac\u00a3]?\s?"
    r"\d[\d,]*(?:\.\d+)?\s*(?:[kK])?)?"
    r"(?:\s*(?:/|\bper\s+)(?:hr|hour|h|mo|month|yr|year|wk|week)\b)"
    r"|[\$\u20ac\u00a3]\s?\d[\d,]*(?:\.\d+)?\s*[kK]"
    r"(?:\s*(?:-|to|\u2013|\u2014)\s*[\$\u20ac\u00a3]?\s?"
    r"\d[\d,]*(?:\.\d+)?\s*[kK])?",
    re.IGNORECASE,
)


# Resolves relative links and blocks non-http(s) URLs such as javascript:.
def sanitize_job_link(source_url, raw_href):
    """Resolves a scraped href and restricts schemes to http/https."""
    if not raw_href or raw_href == "#":
        return "#"
    resolved = urljoin(source_url, str(raw_href).strip())
    scheme = urlparse(resolved).scheme.lower()
    return resolved if scheme in ("http", "https") else "#"


# Checks whether a URL targets a GitHub repository or file blob page.
def is_github_repo_url(url):
    """Returns True for github.com/<owner>/<repo> pages."""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if host not in _GITHUB_HOSTS:
        return False
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return False
    return parts[0].lower() not in _NON_REPO_PREFIXES


# Extracts the active branch name from GitHub's embedded React payload.
def extract_github_default_branch(html_text):
    """Reads refInfo.name from react-app.embeddedData JSON if present."""
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    script = soup.find("script", {"data-target": "react-app.embeddedData"})
    if not script or not script.string:
        return ""
    try:
        data = json.loads(script.string)
        route = data.get("payload", {}).get("codeViewRepoRoute", {})
        branch = route.get("refInfo", {}).get("name", "")
        return str(branch).strip()
    except Exception:
        return ""


# Builds candidate raw.githubusercontent.com URLs for a GitHub repo/blob.
def build_github_raw_candidates(url, html_text=""):
    """Returns ordered raw README or blob URLs for a GitHub repo page."""
    parsed = urlparse((url or "").strip())
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return []

    owner, repo = parts[0], parts[1]
    if len(parts) >= 5 and parts[2] == "blob":
        branch = parts[3]
        file_path = "/".join(parts[4:])
        return [
            f"https://raw.githubusercontent.com/{owner}/{repo}/"
            f"{branch}/{file_path}"
        ]

    explicit_branch = (
        parts[3] if len(parts) >= 4 and parts[2] == "tree" else ""
    )
    detected_branch = extract_github_default_branch(html_text)
    branches = []
    for candidate in (explicit_branch, detected_branch, "main", "master"):
        if candidate and candidate not in branches:
            branches.append(candidate)

    return [
        f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/README.md"
        for branch in branches
    ]


# Checks whether an HTML table is a repository file listing or non-job table.
def _is_non_job_table(table, headers):
    """Returns True for GitHub OverviewTable or commit-listing tables."""
    classes = " ".join(table.get("class") or []).lower()
    if "overviewtable" in classes:
        return True
    lowered = {h.lower() for h in headers}
    return bool({"last commit message", "last commit date"} & lowered)


# Maps header strings to canonical job posting field indices.
def _match_header_field(header_text):
    """Matches a single table header label to a canonical posting field."""
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", header_text.lower()).strip()
    for field, aliases in _HEADER_ALIASES.items():
        if cleaned in aliases:
            return field
    for field, aliases in _HEADER_ALIASES.items():
        if any(alias in cleaned.split() for alias in aliases):
            return field
    return None


# Resolves column indices from header names or falls back to positional map.
def _resolve_column_map(headers):
    """Returns field->index mapping or None if headered table lacks job cols."""
    if not headers:
        return {"company": 0, "title": 1, "location": 2, "date_added": 3}

    col_map = {}
    for idx, label in enumerate(headers):
        field = _match_header_field(label)
        if field and field not in col_map:
            col_map[field] = idx

    if "company" not in col_map or "title" not in col_map:
        return None
    return col_map


# Extracts header labels from a table's <thead> or first <th> row.
def _extract_table_headers(table):
    """Returns normalized header text list for an HTML table."""
    thead = table.find("thead")
    header_row = thead.find("tr") if thead else None
    if not header_row:
        first_row = table.find("tr")
        if first_row and first_row.find("th"):
            header_row = first_row
    if not header_row:
        return []
    return [th.get_text(" ", strip=True) for th in header_row.find_all("th")]


# Extracts location text cleanly, removing <details><summary> counts.
def _extract_location_text(cell):
    """Formats single or multi-location <details> cells cleanly."""
    details = cell.find("details")
    if not details:
        return cell.get_text(", ", strip=True)
    clone = BeautifulSoup(str(details), "html.parser")
    for summary in clone.find_all("summary"):
        summary.decompose()
    return clone.get_text(", ", strip=True)


# Picks the apply URL from the dedicated link column or row fallback.
def _extract_row_link(row, cols, col_map, source_url):
    """Extracts and sanitizes the application link for one HTML row."""
    link_idx = col_map.get("link")
    if link_idx is not None and link_idx < len(cols):
        link_tag = cols[link_idx].find("a", href=True)
        raw_href = link_tag["href"] if link_tag else "#"
        return sanitize_job_link(source_url, raw_href)

    link_tag = row.find("a", href=True)
    raw_href = link_tag["href"] if link_tag else "#"
    return sanitize_job_link(source_url, raw_href)


# Converts HTML job descriptions into clean, bounded plain text.
def clean_html_description(raw_html, max_chars=MAX_DESCRIPTION_CHARS):
    """Unescapes HTML, strips markup tags, and truncates to max_chars."""
    if not raw_html:
        return ""
    unescaped = html.unescape(str(raw_html))
    text = BeautifulSoup(unescaped, "html.parser").get_text(" ", strip=True)
    normalized = " ".join(text.split())
    if len(normalized) <= max_chars:
        return normalized
    return normalized[:max_chars].rstrip()


# Extracts salary text from raw text using compensation patterns.
def extract_salary_text(raw_text):
    """Returns matched compensation string (e.g. '$50/hr') or empty string."""
    if not raw_text:
        return ""
    match = _SALARY_RE.search(str(raw_text))
    if not match:
        return ""
    return " ".join(match.group(0).split())


# Resolves salary from a mapped salary column or scans row text dynamically.
def _extract_row_salary(cell_texts, col_map):
    """Returns column salary text when present, else extracts inline pay."""
    salary_idx = col_map.get("salary")
    if salary_idx is not None and salary_idx < len(cell_texts):
        return " ".join(cell_texts[salary_idx].split())
    for text in cell_texts:
        found = extract_salary_text(text)
        if found:
            return found
    return ""


# Resolves continuation arrows using the most recent company name.
def _resolve_company_name(raw_company, last_company):
    """Carries forward last_company when a row uses a continuation arrow."""
    cleaned = raw_company.strip()
    if cleaned.startswith("\u21b3"):
        return last_company if last_company else cleaned
    return cleaned


# Parses all valid job rows from a single HTML <table> element.
def _parse_single_html_table(table, source_url):
    """Extracts job dicts from one HTML table using header-aware mapping."""
    headers = _extract_table_headers(table)
    if _is_non_job_table(table, headers):
        return []

    col_map = _resolve_column_map(headers)
    if not col_map:
        return []

    min_cols = max(col_map.values()) + 1
    parsed_jobs = []
    last_company = ""

    for row in table.find_all("tr"):
        cols = row.find_all("td")
        if len(cols) < min_cols:
            continue
        company = _resolve_company_name(
            cols[col_map["company"]].get_text(" ", strip=True),
            last_company,
        )
        if not company:
            continue
        last_company = company
        cell_texts = [col.get_text(" ", strip=True) for col in cols]
        loc_idx = col_map.get("location")
        date_idx = col_map.get("date_added")
        location = (
            _extract_location_text(cols[loc_idx])
            if loc_idx is not None and loc_idx < len(cols)
            else ""
        )
        raw_date = (
            cell_texts[date_idx]
            if date_idx is not None and date_idx < len(cell_texts)
            else ""
        )
        parsed_jobs.append({
            "company": company,
            "title": cell_texts[col_map["title"]],
            "salary": _extract_row_salary(cell_texts, col_map),
            "location": location,
            "description": "",
            "date_added": parse_posted_date(raw_date),
            "link": _extract_row_link(row, cols, col_map, source_url),
            "source_url": source_url,
        })

    return parsed_jobs


# Extracts internship rows across all compatible HTML tables in a page.
def parse_html_table_postings(html_text, source_url):
    """Parses valid job-board HTML tables into normalized posting dicts."""
    if not html_text:
        return []
    soup = BeautifulSoup(html_text, "html.parser")
    parsed_jobs = []
    for table in soup.find_all("table"):
        parsed_jobs.extend(_parse_single_html_table(table, source_url))
    return parsed_jobs


# Splits a single Markdown pipe-table line into stripped cell strings.
def _split_md_row(line):
    """Splits a '| a | b |' Markdown row into cell text values."""
    stripped = line.strip()
    if not stripped.startswith("|"):
        return []
    inner = stripped.strip("|")
    return [cell.strip() for cell in inner.split("|")]


# Checks whether a line is a Markdown table separator row ('| --- | --- |').
def _is_md_separator(line):
    """Returns True if line looks like a Markdown pipe-table divider."""
    cells = _split_md_row(line)
    if not cells:
        return False
    return all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells)


# Strips Markdown bold/link formatting to yield clean display text.
def _clean_md_text(cell_text):
    """Removes Markdown link/bold syntax from a cell string."""
    plain = _MD_LINK_RE.sub(r"\1", cell_text)
    return plain.replace("**", "").replace("__", "").strip()


# Extracts the first Markdown HTTP(S) link from a cell or full row.
def _extract_md_link(cells, col_map, source_url):
    """Extracts and sanitizes an application URL from Markdown cells."""
    link_idx = col_map.get("link")
    if link_idx is not None and link_idx < len(cells):
        match = _MD_LINK_RE.search(cells[link_idx])
        return sanitize_job_link(source_url, match.group(2)) if match else "#"
    joined = " ".join(cells)
    match = _MD_LINK_RE.search(joined)
    return sanitize_job_link(source_url, match.group(2)) if match else "#"


# Parses a single Markdown pipe-table row into a posting dict or None.
def _parse_md_data_row(cells, col_map, last_company, source_url):
    """Builds a normalized job dict from one Markdown table row."""
    min_cols = max(col_map.values()) + 1
    if len(cells) < min_cols:
        return None, last_company
    company = _resolve_company_name(
        _clean_md_text(cells[col_map["company"]]), last_company
    )
    if not company:
        return None, last_company
    cleaned_cells = [_clean_md_text(cell) for cell in cells]
    loc_idx = col_map.get("location")
    date_idx = col_map.get("date_added")
    location = (
        cleaned_cells[loc_idx]
        if loc_idx is not None and loc_idx < len(cleaned_cells)
        else ""
    )
    raw_date = (
        cleaned_cells[date_idx]
        if date_idx is not None and date_idx < len(cleaned_cells)
        else ""
    )
    job = {
        "company": company,
        "title": cleaned_cells[col_map["title"]],
        "salary": _extract_row_salary(cleaned_cells, col_map),
        "location": location,
        "description": "",
        "date_added": parse_posted_date(raw_date),
        "link": _extract_md_link(cells, col_map, source_url),
        "source_url": source_url,
    }
    return job, company


# Consumes consecutive Markdown data rows starting after the separator.
def _consume_md_table(lines, start_idx, col_map, source_url):
    """Parses one Markdown pipe table and returns (jobs, next_line_idx)."""
    jobs = []
    last_company = ""
    idx = start_idx
    while idx < len(lines) and lines[idx].strip().startswith("|"):
        cells = _split_md_row(lines[idx])
        job, last_company = _parse_md_data_row(
            cells, col_map, last_company, source_url
        )
        if job:
            jobs.append(job)
        idx += 1
    return jobs, idx


# Parses Markdown pipe tables when a README omits HTML <table> markup.
def parse_markdown_table_postings(markdown_text, source_url):
    """Parses Markdown pipe tables into normalized posting dicts."""
    if not markdown_text:
        return []
    lines = markdown_text.splitlines()
    parsed_jobs = []
    idx = 0

    while idx + 1 < len(lines):
        headers = _split_md_row(lines[idx])
        if not headers or not _is_md_separator(lines[idx + 1]):
            idx += 1
            continue
        col_map = _resolve_column_map(headers)
        if not col_map:
            idx += 2
            continue
        table_jobs, idx = _consume_md_table(
            lines, idx + 2, col_map, source_url
        )
        parsed_jobs.extend(table_jobs)

    return parsed_jobs


# Collects Schema.org JobPosting objects from parsed JSON-LD payloads.
def _collect_jsonld_items(node):
    """Flattens single dicts, lists, and @graph containers."""
    if isinstance(node, list):
        items = []
        for entry in node:
            items.extend(_collect_jsonld_items(entry))
        return items
    if not isinstance(node, dict):
        return []
    if "@graph" in node:
        return _collect_jsonld_items(node["@graph"])
    node_type = node.get("@type", "")
    types = node_type if isinstance(node_type, list) else [node_type]
    if "JobPosting" in types:
        return [node]
    return []


# Extracts location string from Schema.org jobLocation structures.
def _extract_jsonld_location(job_loc):
    """Formats Schema.org Place or PostalAddress location entries."""
    if isinstance(job_loc, list):
        parts = [_extract_jsonld_location(item) for item in job_loc]
        return ", ".join(part for part in parts if part)
    if isinstance(job_loc, str):
        return job_loc.strip()
    if not isinstance(job_loc, dict):
        return ""
    addr = job_loc.get("address")
    if isinstance(addr, dict):
        fields = [
            addr.get("addressLocality", ""),
            addr.get("addressRegion", ""),
            addr.get("addressCountry", ""),
        ]
        joined = ", ".join(str(f).strip() for f in fields if f)
        if joined:
            return joined
    return str(job_loc.get("name", "")).strip()


# Formats a Schema.org QuantitativeValue dict into a salary string.
def _format_quantitative_value(val, symbol):
    """Extracts min/max or single salary amount from QuantitativeValue."""
    min_v = val.get("minValue", "")
    max_v = val.get("maxValue", "")
    unit = str(val.get("unitText", "")).lower()
    suffix = f"/{unit}" if unit else ""
    if min_v and max_v:
        return f"{symbol}{min_v} - {symbol}{max_v}{suffix}"
    single = val.get("value") or min_v or max_v
    return f"{symbol}{single}{suffix}" if single else ""


# Formats Schema.org baseSalary or falls back to description salary text.
def _extract_jsonld_salary(item, description):
    """Extracts structured MonetaryAmount salary or inline description pay."""
    base = item.get("baseSalary")
    if isinstance(base, dict):
        val = base.get("value")
        currency = str(base.get("currency", "$") or "$").strip()
        symbol = "$" if currency.upper() == "USD" else f"{currency} "
        if isinstance(val, dict):
            formatted = _format_quantitative_value(val, symbol)
            if formatted:
                return formatted
        elif val:
            return f"{symbol}{val}"
    return extract_salary_text(description)


# Converts an ISO-8601 date prefix (YYYY-MM-DD) into Mon-DD-YYYY format.
def _format_iso_date_str(date_str):
    """Formats YYYY-MM-DD strings consistently with parse_posted_date."""
    cleaned = str(date_str or "").strip()
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", cleaned)
    if not match:
        return parse_posted_date(cleaned)
    year, month, day = match.groups()
    months = (
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    )
    idx = int(month) - 1
    if 0 <= idx < 12:
        return f"{months[idx]}-{day}-{year}"
    return parse_posted_date(cleaned)


# Normalizes one Schema.org JobPosting dictionary into a posting record.
def _parse_single_jsonld_item(item, source_url):
    """Converts one JSON-LD JobPosting object into a posting dict."""
    title = str(item.get("title", "")).strip()
    if not title:
        return None
    org = item.get("hiringOrganization") or {}
    company = (
        str(org.get("name", "")).strip()
        if isinstance(org, dict)
        else str(org).strip()
    )
    desc = clean_html_description(item.get("description", ""))
    loc = _extract_jsonld_location(item.get("jobLocation"))
    raw_url = item.get("url") or source_url
    return {
        "company": company or "Unknown Company",
        "title": title,
        "salary": _extract_jsonld_salary(item, desc),
        "location": loc,
        "description": desc,
        "date_added": _format_iso_date_str(item.get("datePosted")),
        "link": sanitize_job_link(source_url, raw_url),
        "source_url": source_url,
    }


# Extracts Schema.org JobPosting entries embedded in HTML JSON-LD scripts.
def parse_jsonld_job_postings(html_text, source_url):
    """Parses Schema.org JobPosting JSON-LD scripts from career HTML."""
    if not html_text or "application/ld+json" not in html_text.lower():
        return []
    soup = BeautifulSoup(html_text, "html.parser")
    parsed_jobs = []

    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except Exception:
            continue
        for item in _collect_jsonld_items(payload):
            job = _parse_single_jsonld_item(item, source_url)
            if job:
                parsed_jobs.append(job)

    return parsed_jobs


# Extracts postings from HTML/Markdown tables, falling back to JSON-LD.
def parse_postings_from_document(content, source_url):
    """Parses internship postings from HTML, Markdown, or JSON-LD."""
    jobs = parse_html_table_postings(content, source_url)
    if jobs:
        return jobs
    md_jobs = parse_markdown_table_postings(content, source_url)
    if md_jobs:
        return md_jobs
    return parse_jsonld_job_postings(content, source_url)
