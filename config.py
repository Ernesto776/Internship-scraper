"""Centralized runtime configuration and public demo constants."""

import os
import secrets
from dotenv import load_dotenv

load_dotenv()

REQUEST_TIMEOUT_SECONDS = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "12"))
MAX_SCRAPE_BYTES = int(os.getenv("MAX_SCRAPE_BYTES", str(5 * 1024 * 1024)))
MAX_REDIRECTS = int(os.getenv("MAX_REDIRECTS", "5"))
SCRAPE_COOLDOWN_SECONDS = int(os.getenv("SCRAPE_COOLDOWN_SECONDS", "5"))

VERIFY_CODE_TTL_SECONDS = int(os.getenv("VERIFY_CODE_TTL_SECONDS", "600"))
VERIFY_SEND_COOLDOWN_SECONDS = int(
    os.getenv("VERIFY_SEND_COOLDOWN_SECONDS", "60")
)
VERIFY_WINDOW_SECONDS = int(os.getenv("VERIFY_WINDOW_SECONDS", "900"))
VERIFY_MAX_SENDS_PER_WINDOW = int(
    os.getenv("VERIFY_MAX_SENDS_PER_WINDOW", "3")
)
VERIFY_MAX_ATTEMPTS = int(os.getenv("VERIFY_MAX_ATTEMPTS", "5"))
ALERT_COOLDOWN_SECONDS = int(os.getenv("ALERT_COOLDOWN_SECONDS", "30"))

_FALLBACK_SECRET = secrets.token_hex(32)

DEMO_BANNER_UNVERIFIED = (
    "Public Demo Mode: You can search and scrape compatible sites below "
    "to view tables and graphs immediately. To prevent spam abuse, email "
    "alerts require verifying ownership of your email via a 6-digit code "
    "or clickable verification link in the sidebar."
)

DEMO_BANNER_VERIFIED = (
    "Email Verified: Full session access unlocked. Scraped results stay "
    "in your current session, and internship alerts can be sent only to "
    "your verified address."
)

PRESET_DEMO_URLS = {
    "Custom URL": "",
    "SimplifyJobs Summer 2027 Internships (GitHub)": (
        "https://github.com/SimplifyJobs/Summer2027-Internships"
    ),
}


# Parses boolean environment flags consistently across platforms.
def get_bool_env(name, default=False):
    """Returns True when the named env var holds a truthy value."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# Checks whether public demo mode is currently active.
def is_demo_mode():
    """Returns True if DEMO_MODE is active in the environment."""
    return get_bool_env("DEMO_MODE", False)


# Returns the public app base URL used for email verification links.
def get_app_base_url():
    """Returns stripped APP_BASE_URL without a trailing slash."""
    return os.getenv("APP_BASE_URL", "").strip().rstrip("/")


# Returns the HMAC signing secret for verification link tokens.
def get_verification_secret():
    """Returns VERIFICATION_SECRET or a process-local fallback secret."""
    configured = os.getenv("VERIFICATION_SECRET", "").strip()
    return configured if configured else _FALLBACK_SECRET
