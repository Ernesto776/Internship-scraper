"""Email ownership verification using 6-digit OTPs and HMAC links."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from config import (
    VERIFY_CODE_TTL_SECONDS,
    VERIFY_MAX_ATTEMPTS,
    VERIFY_MAX_SENDS_PER_WINDOW,
    VERIFY_SEND_COOLDOWN_SECONDS,
    VERIFY_WINDOW_SECONDS,
    get_verification_secret,
)

EMAIL_REGEX = re.compile(
    r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
)
_MAX_TRACKED_KEYS = 1000
_STATE_LOCK = threading.Lock()
_SEND_HISTORY = {}
_USED_NONCES = {}


# Validates email syntax and blocks header-injection characters.
def validate_email_address(email):
    """Returns (is_valid, normalized_email, error_message)."""
    if not isinstance(email, str):
        return False, "", "Email must be a text string."

    if any(ch in email for ch in ("\r", "\n", ",", ";", "<", ">")):
        return False, "", "Email contains disallowed characters."

    cleaned = email.strip().lower()
    if not cleaned or len(cleaned) > 254:
        return False, "", "Please enter a valid email address."

    if not EMAIL_REGEX.match(cleaned):
        return False, "", "Please enter a valid email address."

    return True, cleaned, ""


# Prunes expired send timestamps and enforces bounded in-memory size.
def _prune_send_history(now_ts):
    """Removes expired timestamps across tracked email addresses."""
    cutoff = now_ts - VERIFY_WINDOW_SECONDS
    stale_keys = []
    for addr, stamps in _SEND_HISTORY.items():
        fresh = [ts for ts in stamps if ts > cutoff]
        if fresh:
            _SEND_HISTORY[addr] = fresh
        else:
            stale_keys.append(addr)

    for addr in stale_keys:
        del _SEND_HISTORY[addr]

    while len(_SEND_HISTORY) > _MAX_TRACKED_KEYS:
        oldest_key = next(iter(_SEND_HISTORY))
        del _SEND_HISTORY[oldest_key]


# Checks whether another verification email may be sent to this recipient.
def check_send_limit(email, now_ts=None):
    """Returns (allowed, wait_seconds, message) for anti-spam throttling."""
    is_valid, normalized, err = validate_email_address(email)
    if not is_valid:
        return False, 0, err

    current = now_ts if now_ts is not None else time.time()
    with _STATE_LOCK:
        _prune_send_history(current)
        history = _SEND_HISTORY.get(normalized, [])
        if history:
            since_last = current - history[-1]
            if since_last < VERIFY_SEND_COOLDOWN_SECONDS:
                wait = max(
                    1, int(VERIFY_SEND_COOLDOWN_SECONDS - since_last + 0.999)
                )
                return False, wait, (
                    f"Please wait {wait}s before sending another code."
                )

        if len(history) >= VERIFY_MAX_SENDS_PER_WINDOW:
            oldest = history[0]
            wait = max(1, int(VERIFY_WINDOW_SECONDS - (current - oldest) + 1))
            return False, wait, (
                "Too many verification emails sent to this address. "
                f"Try again in {wait}s."
            )

    return True, 0, ""


# Records a successful verification send timestamp for rate limiting.
def record_send_timestamp(email, now_ts=None):
    """Appends a send timestamp for the given normalized email."""
    is_valid, normalized, _ = validate_email_address(email)
    if not is_valid:
        return
    current = now_ts if now_ts is not None else time.time()
    with _STATE_LOCK:
        _prune_send_history(current)
        _SEND_HISTORY.setdefault(normalized, []).append(current)


# Computes a salted SHA-256 hex digest for a 6-digit verification code.
def _hash_code(code, salt):
    """Hashes a verification code with a per-challenge random salt."""
    material = f"{salt}:{code}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


# Signs an encoded token payload string with the configured HMAC secret.
def _sign_payload(payload_b64):
    """Returns URL-safe base64 HMAC-SHA256 signature for payload_b64."""
    secret = get_verification_secret().encode("utf-8")
    digest = hmac.new(
        secret, payload_b64.encode("utf-8"), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


# Encodes a dictionary into an unpadded URL-safe base64 JSON string.
def _encode_payload(data):
    """Serializes payload dict into URL-safe base64."""
    raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


# Decodes an unpadded URL-safe base64 JSON string back into a dictionary.
def _decode_payload(payload_b64):
    """Deserializes URL-safe base64 payload or returns None on error."""
    try:
        padding = "=" * (-len(payload_b64) % 4)
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


# Issues a 6-digit OTP challenge and signed verification link token.
def issue_verification_challenge(email, base_url="", now_ts=None):
    """Returns (challenge_state, plain_code, verify_url) for a recipient."""
    is_valid, normalized, err = validate_email_address(email)
    if not is_valid:
        raise ValueError(err)

    current = now_ts if now_ts is not None else time.time()
    expires_at = int(current) + VERIFY_CODE_TTL_SECONDS
    plain_code = f"{secrets.randbelow(1_000_000):06d}"
    salt = secrets.token_hex(8)
    nonce = secrets.token_urlsafe(16)

    challenge = {
        "email": normalized,
        "salt": salt,
        "code_digest": _hash_code(plain_code, salt),
        "expires_at": expires_at,
        "attempts": 0,
    }

    payload_b64 = _encode_payload({
        "email": normalized,
        "exp": expires_at,
        "nonce": nonce,
    })
    token = f"{payload_b64}.{_sign_payload(payload_b64)}"

    cleaned_base = (base_url or "").strip().rstrip("/")
    verify_url = (
        f"{cleaned_base}/?verify_token={token}" if cleaned_base else ""
    )
    return challenge, plain_code, verify_url


# Validates a user-entered 6-digit OTP against the session challenge.
def verify_otp_code(challenge, submitted_code, now_ts=None):
    """Returns (verified, updated_challenge, message) for OTP entry."""
    if not challenge:
        return False, None, "Request a verification code first."

    current = now_ts if now_ts is not None else time.time()
    if current > float(challenge.get("expires_at", 0)):
        return False, None, "Verification code expired. Request a new one."

    attempts = int(challenge.get("attempts", 0))
    if attempts >= VERIFY_MAX_ATTEMPTS:
        return False, None, "Too many failed attempts. Request a new code."

    cleaned = (submitted_code or "").strip().replace(" ", "")
    if not cleaned.isdigit() or len(cleaned) != 6:
        return False, challenge, "Enter the 6-digit numeric code."

    expected = challenge.get("code_digest", "")
    candidate = _hash_code(cleaned, challenge.get("salt", ""))
    if hmac.compare_digest(candidate, expected):
        return True, None, f"Verified {challenge['email']}!"

    next_attempts = attempts + 1
    if next_attempts >= VERIFY_MAX_ATTEMPTS:
        return False, None, (
            "Too many incorrect attempts. Please request a new code."
        )

    updated = dict(challenge)
    updated["attempts"] = next_attempts
    remaining = VERIFY_MAX_ATTEMPTS - next_attempts
    return False, updated, f"Incorrect code. {remaining} attempt(s) left."


# Marks a link nonce as consumed if unseen and prunes expired nonces.
def _consume_nonce(nonce, expires_at, now_ts):
    """Returns True on first use of a nonce, False if already replayed."""
    if not nonce:
        return False
    with _STATE_LOCK:
        expired = [k for k, exp in _USED_NONCES.items() if exp <= now_ts]
        for key in expired:
            del _USED_NONCES[key]

        if nonce in _USED_NONCES:
            return False

        while len(_USED_NONCES) >= _MAX_TRACKED_KEYS:
            oldest_key = next(iter(_USED_NONCES))
            del _USED_NONCES[oldest_key]

        _USED_NONCES[nonce] = expires_at
    return True


# Verifies a signed ?verify_token=... link and prevents replay.
def verify_magic_token(token, now_ts=None):
    """Returns (verified, email, message) for a verification link."""
    cleaned = (token or "").strip()
    if "." not in cleaned:
        return False, "", "Invalid verification link format."

    payload_b64, sig_b64 = cleaned.split(".", 1)
    expected_sig = _sign_payload(payload_b64)
    if not hmac.compare_digest(sig_b64, expected_sig):
        return False, "", "Verification link signature is invalid."

    data = _decode_payload(payload_b64)
    if not data:
        return False, "", "Malformed verification link payload."

    is_valid, email, err = validate_email_address(data.get("email", ""))
    if not is_valid:
        return False, "", err

    current = now_ts if now_ts is not None else time.time()
    exp = float(data.get("exp", 0))
    if current > exp:
        return False, "", "Verification link has expired."

    if not _consume_nonce(data.get("nonce", ""), exp, current):
        return False, "", "Verification link has already been used."

    return True, email, f"Verified {email} via link!"


# Clears process-local limiter and nonce caches (for unit tests).
def reset_verifier_state():
    """Resets in-memory send history and used nonces."""
    with _STATE_LOCK:
        _SEND_HISTORY.clear()
        _USED_NONCES.clear()
