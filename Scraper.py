from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import html
import os
import signal
import smtplib
from ats_adapters import detect_ats_board, parse_ats_response
from config import (
    MAX_ATS_API_BYTES,
    MAX_EMAIL_ROWS,
    REQUEST_TIMEOUT_SECONDS,
    is_demo_mode,
)
from db import get_connection, get_scraper_status, init_db
from dotenv import load_dotenv
from email_verifier import validate_email_address
from job_parser import (
    build_github_raw_candidates,
    is_github_repo_url,
    parse_html_table_postings,
    parse_postings_from_document,
    sanitize_job_link,
)
import requests
from url_guard import fetch_safe_html

load_dotenv()

# --- .env FALLBACK CONFIGURATION ---
# Gets the raw URLs and loops through them
URL_LIST = os.getenv("TARGET_URLS", "https://example.com/target-page")
TARGET_URLS = [url.strip() for url in URL_LIST.split(",") if url.strip()]

# Configure the sending and receiving email
SENDER_EMAIL = os.getenv("ALERT_EMAIL", "your_email@gmail.com")
SENDER_PASSWORD = os.getenv("ALERT_PASSWORD", "your_app_password")
RECEIVER_EMAIL = os.getenv("ALERT_RECEIVER", "your_email@gmail.com")

_INITIAL_SENDER_EMAIL = SENDER_EMAIL
_INITIAL_SENDER_PASSWORD = SENDER_PASSWORD

CHECK_INTERVAL_SECONDS = int(os.getenv("CHECK_INTERVAL", "900"))

def is_scraper_enabled():
    return get_scraper_status("scraper_status", "active") == "active"

_sanitize_job_link = sanitize_job_link
_parse_html_table_postings = parse_html_table_postings


# Fetches raw text for a URL using SSRF-safe or standard HTTP requests.
def _fetch_document_text(url, headers, validate_url, max_bytes=None):
    """Downloads document text and returns (text, success_bool)."""
    if validate_url:
        kwargs = {"headers": headers, "timeout": REQUEST_TIMEOUT_SECONDS}
        if max_bytes is not None:
            kwargs["max_bytes"] = max_bytes
        html_text, err = fetch_safe_html(url, **kwargs)
        if err:
            print(f"Notice: Blocked or failed fetch for {url}: ({err}).")
            return "", False
        return html_text, True

    try:
        response = requests.get(
            url, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS
        )
        response.raise_for_status()
        return response.text, True
    except Exception as e:
        print(f"Notice: Could not fetch {url}: ({e}).")
        return "", False


# Fetches and parses postings from a detected Greenhouse/Lever/Ashby board.
def _fetch_ats_postings(board_info, source_url, headers, validate_url):
    """Queries public ATS JSON endpoint with optional lightweight fallback."""
    api_url = board_info["api_url"]
    json_text, ok = _fetch_document_text(
        api_url, headers, validate_url, max_bytes=MAX_ATS_API_BYTES
    )
    if not ok and board_info.get("fallback_url"):
        json_text, ok = _fetch_document_text(
            board_info["fallback_url"],
            headers,
            validate_url,
            max_bytes=MAX_ATS_API_BYTES,
        )
    if not ok:
        return []
    return parse_ats_response(
        board_info["ats_type"],
        json_text,
        source_url,
        company_fallback=board_info["company"],
    )


# Resolves and parses a GitHub repository URL into job postings.
def _fetch_github_postings(url, doc_text, headers, validate_url):
    """Downloads raw README candidates for a GitHub repo and parses jobs."""
    for raw_url in build_github_raw_candidates(url, doc_text):
        raw_text, raw_ok = _fetch_document_text(raw_url, headers, validate_url)
        if not raw_ok:
            continue
        jobs = parse_postings_from_document(raw_text, url)
        if jobs:
            return jobs
    return []


def fetch_postings(url, validate_url=False):
    """Fetches and parses postings from one URL."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept-language": "en-US,en;q=0.9",
    }

    direct_ats = detect_ats_board(url)
    if direct_ats:
        return _fetch_ats_postings(direct_ats, url, headers, validate_url)

    doc_text, ok = _fetch_document_text(url, headers, validate_url)
    if not ok:
        return []

    if is_github_repo_url(url):
        return _fetch_github_postings(url, doc_text, headers, validate_url)

    jobs = parse_postings_from_document(doc_text, url)
    if jobs:
        return jobs

    embedded_ats = detect_ats_board(url, doc_text)
    if embedded_ats:
        return _fetch_ats_postings(embedded_ats, url, headers, validate_url)
    return []


# Resolves active SMTP sender credentials from module config or environment.
def _resolve_smtp_credentials():
    """Returns stripped (sender_email, sender_password) for SMTP login."""
    raw_sender = (
        SENDER_EMAIL
        if SENDER_EMAIL != _INITIAL_SENDER_EMAIL
        else os.getenv("ALERT_EMAIL", SENDER_EMAIL)
    )
    raw_password = (
        SENDER_PASSWORD
        if SENDER_PASSWORD != _INITIAL_SENDER_PASSWORD
        else os.getenv("ALERT_PASSWORD", SENDER_PASSWORD)
    )
    clean_sender = str(raw_sender or "").strip()
    clean_password = "".join(str(raw_password or "").split())
    return clean_sender, clean_password


# Sends a MIME HTML/text email and returns (sent, reason_code).
def _send_smtp_message_with_status(
    recipient, subject, html_content, plain_text=""
):
    """Delivers an email via SMTP and returns (sent, safe_reason_code)."""
    is_valid, clean_recipient, err = validate_email_address(recipient)
    if not is_valid:
        print(f"Blocked invalid email recipient: {err}")
        return False, "invalid_recipient"

    sender_email, sender_password = _resolve_smtp_credentials()
    if (
        not sender_email
        or not sender_password
        or sender_email == "your_email@gmail.com"
        or sender_password == "your_app_password"
    ):
        print("SMTP credentials are not configured.")
        return False, "missing_config"

    sender_ok, clean_sender, _ = validate_email_address(sender_email)
    if not sender_ok:
        print("Configured SMTP sender email is invalid.")
        return False, "invalid_sender"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = clean_sender
    msg["To"] = clean_recipient
    if plain_text:
        msg.attach(MIMEText(plain_text, "plain"))
    msg.attach(MIMEText(html_content, "html"))

    try:
        with smtplib.SMTP(
            "smtp.gmail.com", 587, timeout=REQUEST_TIMEOUT_SECONDS
        ) as server:
            server.starttls()
            server.login(clean_sender, sender_password)
            server.sendmail(clean_sender, clean_recipient, msg.as_string())
        print(f"Email successfully sent to {clean_recipient}")
        return True, ""
    except smtplib.SMTPAuthenticationError:
        print("SMTP authentication failed. Verify sender app password.")
        return False, "auth_failed"
    except smtplib.SMTPException as exc:
        print(f"SMTP error occurred ({type(exc).__name__}).")
        return False, "smtp_error"
    except OSError as exc:
        print(f"SMTP connection error ({type(exc).__name__}).")
        return False, "connection_failed"


# Sends a MIME HTML/text email through Gmail SMTP with validation.
def _send_smtp_message(recipient, subject, html_content, plain_text=""):
    """Delivers an email via SMTP and returns True on success."""
    sent, _ = _send_smtp_message_with_status(
        recipient, subject, html_content, plain_text=plain_text
    )
    return sent


# Builds verification email content and returns (sent, reason_code).
def send_verification_email_with_status(recipient, code, verify_url=""):
    """Sends ownership verification email and returns (sent, reason_code)."""
    safe_code = html.escape(str(code))
    link_block = ""
    plain_link = ""
    if verify_url:
        safe_url = html.escape(verify_url, quote=True)
        link_block = (
            f'<p style="margin: 16px 0;">'
            f'<a href="{safe_url}" target="_blank" '
            f'style="background-color: #2a8a5e; color: white; '
            f'padding: 10px 18px; text-decoration: none; '
            f'border-radius: 6px; font-weight: bold;">'
            f"Verify Email Address</a></p>"
            f'<p style="font-size: 12px; color: #555;">'
            f"Or copy this link: {safe_url}</p>"
        )
        plain_link = f"\nOr open this verification link:\n{verify_url}\n"

    html_content = (
        "<h2>Verify Your Email for Internship Tracker</h2>"
        "<p>Enter this 6-digit verification code on the dashboard:</p>"
        f'<div style="font-size: 28px; font-weight: bold; '
        f'letter-spacing: 6px; padding: 12px 18px; '
        f'background: #f4f6f8; display: inline-block; border-radius: 6px;">'
        f"{safe_code}</div>"
        f"{link_block}"
        "<p>This code and link expire in 10 minutes.</p>"
    )
    plain_text = (
        "Verify Your Email for Internship Tracker\n\n"
        f"Verification code: {code}\n"
        f"{plain_link}\n"
        "Expires in 10 minutes."
    )
    return _send_smtp_message_with_status(
        recipient,
        "Your Internship Tracker Verification Code",
        html_content,
        plain_text=plain_text,
    )


# Sends a verification email containing both a 6-digit OTP and optional link.
def send_verification_email(recipient, code, verify_url=""):
    """Sends an ownership verification email with code and link."""
    sent, _ = send_verification_email_with_status(
        recipient, code, verify_url=verify_url
    )
    return sent


# Formats a single escaped HTML table row for an internship alert email.
def _format_alert_row(job):
    """Builds an HTML-escaped table row for one posting."""
    company = html.escape(str(job.get("company", "Not Listed")))
    title = html.escape(str(job.get("title", "N/A")))
    salary = html.escape(str(job.get("salary") or "Not Listed"))
    location = html.escape(str(job.get("location", "N/A")))
    date_added = html.escape(str(job.get("date_added", "Not Found")))
    safe_link = html.escape(
        _sanitize_job_link("https://", job.get("link", "#")), quote=True
    )
    return (
        "<tr>"
        f"<td><b>{company}</b></td>"
        f"<td>{title}</td>"
        f"<td>{salary}</td>"
        f"<td>{location}</td>"
        f"<td>{date_added}</td>"
        '<td style="text-align: center;">'
        f'<a href="{safe_link}" target="_blank" '
        'style="background-color: #2a8a5e; color: white; '
        "padding: 6px 12px; text-decoration: none; border-radius: 4px; "
        'font-weight: bold; display: inline-block;">Apply now</a>'
        "</td></tr>"
    )


# Sends job alert email and returns (sent, reason_code).
def send_email_alert_with_status(new_postings, recipient=None, verified=False):
    """Sends HTML job alert summary and returns (sent, safe_reason_code)."""
    if not new_postings:
        return False, "no_postings"

    if is_demo_mode():
        if not verified or not recipient:
            print("Demo mode: email alerts require verified ownership.")
            return False, "unverified"
        target_recipient = recipient
    else:
        target_recipient = recipient if recipient else RECEIVER_EMAIL

    subject = f"{len(new_postings)} New Internship Postings Detected!"
    shown = new_postings[:MAX_EMAIL_ROWS]
    html_rows = "".join(_format_alert_row(job) for job in shown)
    truncation_note = ""
    if len(new_postings) > MAX_EMAIL_ROWS:
        truncation_note = (
            f"<p>Showing first {MAX_EMAIL_ROWS} of {len(new_postings)} "
            "detected postings. Open the dashboard to view all roles.</p>"
        )
    html_content = (
        "<h2>New Internship Postings Added:</h2>"
        f"{truncation_note}"
        '<table border="1" cellpadding="8" cellspacing="0" '
        'style="border-collapse: collapse;">'
        '<tr style="background-color: #f2f2f2;">'
        "<th>Company</th><th>Role Title</th><th>Salary</th>"
        "<th>Location</th><th>Date Added</th><th>Action</th></tr>"
        f"{html_rows}</table>"
    )
    return _send_smtp_message_with_status(
        target_recipient, subject, html_content
    )


def send_email_alert(new_postings, recipient=None, verified=False):
    """Sends an HTML formatted email summary of newly added job postings."""
    sent, _ = send_email_alert_with_status(
        new_postings, recipient=recipient, verified=verified
    )
    return sent

def process_and_notify():
    if is_demo_mode():
        print("Demo mode active: automated DB/email pipeline skipped.")
        return

    # Checks if the automation is enabled
    if not is_scraper_enabled():
        print(
            f"[{datetime.now().strftime('%H:%M:%S')}] " +
            "The automation is currently paused, skipping checks..."
        )
        return

    raw_urls = get_scraper_status("target_urls", URL_LIST)
    target_urls = [
        url.strip() for url in raw_urls.replace("\n", ",").split(",") if url.strip()
    ]
    receiver_email = get_scraper_status("receiver_email", RECEIVER_EMAIL)

    all_scraped_postings = []

    # Step 1: Gathers posts from all the URLs
    for url in target_urls:
        print(f"Checking: {url}")
        all_scraped_postings.extend(fetch_postings(url))

    if not all_scraped_postings:
        print("No postings were found during this run.")
        return

    # Step 2: Remove duplicates
    conn = get_connection()
    cursor = conn.cursor()
    new_postings = []

    for job in all_scraped_postings:
        # Check if entry already exists
        cursor.execute(
            """
                SELECT id FROM job_postings 
                WHERE company = %s AND title = %s AND location = %s;
            """,
            (job["company"], job["title"], job["location"]),
        )

        if cursor.fetchone() is None:
            cursor.execute(
                """
                    INSERT INTO job_postings (
                        company, title, salary, location,
                        status, notes, description, date_added,
                        link, source_url
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    job["company"],
                    job["title"],
                    job.get("salary", ""),
                    job["location"],
                    job.get("status", "New"),
                    job.get("notes", ""),
                    job.get("description", ""),
                    job["date_added"],
                    job["link"],
                    job.get("source_url", ""),
                ),
            )
            new_postings.append(job)

    conn.commit()
    cursor.close()
    conn.close()

    # Step 3: Send an email if theres a new update
    if new_postings:
        print(
            f"Inserted {len(new_postings)} new posting(s). Triggering email..."
        )
        send_email_alert(new_postings, recipient=receiver_email)
    else:
        print("No new postings found. Everything is up to date.")

if __name__ == "__main__":
    init_db()
    process_and_notify()
    print("Starting the automated internship monitor!")