from datetime import datetime, timedelta
import os
import re
from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import RealDictCursor

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")


# Checks whether a PostgreSQL connection string is configured.
def has_database_config():
    """Returns True when DATABASE_URL is available in the environment."""
    return bool(os.getenv("DATABASE_URL") or DATABASE_URL)


def get_connection():
    db_url = os.getenv("DATABASE_URL") or DATABASE_URL
    if not db_url:
        raise ValueError("DATABASE_URL IS MISSING")
    return psycopg2.connect(db_url)

def init_db():
    # The central scheme initialization for PostgreSQL
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS job_postings (
            id SERIAL PRIMARY KEY,
            company TEXT,
            title TEXT,
            salary TEXT,
            location TEXT,
            status TEXT DEFAULT 'New',
            notes TEXT DEFAULT '',
            description TEXT DEFAULT '',
            date_added TEXT,
            link TEXT,
            source_url TEXT,
            scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
    cursor.execute(
        "ALTER TABLE job_postings ADD COLUMN IF NOT EXISTS salary TEXT;"
    )
    cursor.execute(
        "ALTER TABLE job_postings "
        "ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'New';"
    )
    cursor.execute(
        "ALTER TABLE job_postings "
        "ADD COLUMN IF NOT EXISTS notes TEXT DEFAULT '';"
    )
    cursor.execute(
        "ALTER TABLE job_postings "
        "ADD COLUMN IF NOT EXISTS description TEXT DEFAULT '';"
    )

    # Stores Key-Value
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings(
            key VARCHAR(255) PRIMARY KEY,
            value TEXT
        );
    """)

    conn.commit()
    cursor.close()
    conn.close()

# Changed to allow  status, URLs, and emails to come from db 
def get_scraper_status(key, default_value=""):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM settings WHERE key = %s;", (key,))
        row = cursor.fetchone()
        cursor.close()
        conn.close()
        return row[0] if (row and row [0] is not None) else default_value
    except Exception as e:
        print(f"Database read notice for '{key}': {e}")
        return default_value

def set_scraper_status(key, value):
    # Saves and updates based on the key and value pair
    conn = get_connection()
    cursor = conn.cursor()

    query = """
        INSERT INTO settings (key, value) 
        VALUES (%s, %s)
        ON CONFLICT (key)
        DO UPDATE SET value = EXCLUDED.value;
    """
    cursor.execute(query, (key, str(value)))

    conn.commit()
    cursor.close()
    conn.close()


def parse_posted_date(age_str):
    # Used to convert strings like "2d ago" or "3h ago" into MM-DD-YYYY format
    if not age_str:
        return datetime.now().strftime("%b-%d-%Y")

    age_str = age_str.lower().strip()
    today = datetime.now()

    # Match days to date (2d, 10d, etc.)
    days_match = re.search(r"(\d+)\s*d", age_str)
    if days_match:
        days_ago = int(days_match.group(1))
        return (today - timedelta(days=days_ago)).strftime("%b-%d-%Y")

    # Count as today if site uses h or m 
    if "h" in age_str or "m" in age_str or "today" in age_str:
        return today.strftime("%b-%d-%Y")

    # Return the date if already formatted
    if len(age_str) > 0:
        return age_str 
    else: 
        return today.strftime("%b-%d-%Y")


# Reads stored job postings without mutating tables, returning [] on error.
def fetch_postings_readonly():
    """Fetches job postings read-only for demo startup when DB is present."""
    if not has_database_config():
        return []
    try:
        conn = get_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute(
            "SELECT company, title, salary, location, status, notes, "
            "description, date_added, link, source_url, scraped_at "
            "FROM job_postings;"
        )
        rows = [dict(row) for row in cursor.fetchall()]
        cursor.close()
        conn.close()
        return rows
    except Exception as exc:
        print(f"Read-only DB fetch notice: {exc}")
        return []


# Persists status and notes edits for tracked postings in PostgreSQL.
def update_posting_tracking_batch(changed_rows):
    """Updates status and notes columns for modified job_postings rows."""
    if not changed_rows or not has_database_config():
        return
    conn = get_connection()
    cursor = conn.cursor()
    query = (
        "UPDATE job_postings SET status = %s, notes = %s "
        "WHERE company = %s AND title = %s AND location = %s;"
    )
    for row in changed_rows:
        cursor.execute(
            query,
            (
                row.get("status", "New"),
                row.get("notes", ""),
                row.get("company", ""),
                row.get("title", ""),
                row.get("location", ""),
            ),
        )
    conn.commit()
    cursor.close()
    conn.close()