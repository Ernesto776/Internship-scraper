"""SSRF protection, URL validation, and bounded HTTP fetch helpers."""

import ipaddress
import socket
from urllib.parse import urljoin, urlparse
import requests
from config import MAX_REDIRECTS, MAX_SCRAPE_BYTES, REQUEST_TIMEOUT_SECONDS


# Checks whether an IP string refers to a globally routable address.
def is_public_ip(ip_str):
    """Returns True only if the IP address is public and routable."""
    addr = ipaddress.ip_address(ip_str)
    blocked = (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )
    return not blocked


# Resolves a hostname and confirms every returned IP is publicly routable.
def _validate_hostname_ips(hostname):
    """Validates DNS resolution results for a target hostname."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return False, f"Could not resolve host: {hostname}"

    ips = {info[4][0] for info in infos}
    if not ips:
        return False, f"No IP addresses resolved for host: {hostname}"
    if not all(is_public_ip(ip) for ip in ips):
        return False, "Access to private or internal hosts is blocked."
    return True, ""


# Validates URL scheme, hostname, and DNS target before requesting.
def validate_public_url(url):
    """Validates that a URL uses http/https and targets a public host."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False, "URL cannot be empty."

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        return False, "Only http and https URLs are allowed."
    if not parsed.hostname:
        return False, "URL must include a valid hostname."
    if parsed.username or parsed.password:
        return False, "Embedded credentials in URLs are not allowed."

    return _validate_hostname_ips(parsed.hostname)


# Reads a streaming HTTP response while enforcing a maximum byte cap.
def _read_limited_body(response, max_bytes):
    """Streams response bytes up to max_bytes and decodes text."""
    chunks = []
    total = 0
    for chunk in response.iter_content(chunk_size=8192):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            return "", f"Response exceeded {max_bytes} byte safety limit."
        chunks.append(chunk)

    encoding = response.encoding or "utf-8"
    return b"".join(chunks).decode(encoding, errors="replace"), ""


# Fetches HTML safely by validating initial URLs and every redirect hop.
def fetch_safe_html(
    url,
    headers,
    timeout=REQUEST_TIMEOUT_SECONDS,
    max_bytes=MAX_SCRAPE_BYTES,
    max_redirects=MAX_REDIRECTS,
):
    """Fetches HTML from a public URL without following unsafe redirects."""
    current_url = (url or "").strip()

    for _ in range(max_redirects + 1):
        is_valid, err = validate_public_url(current_url)
        if not is_valid:
            return "", err

        try:
            resp = requests.get(
                current_url,
                headers=headers,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
        except Exception as exc:
            return "", f"Request failed for {current_url}: {exc}"

        if resp.is_redirect or resp.is_permanent_redirect:
            location = resp.headers.get("Location", "")
            resp.close()
            if not location:
                return "", "Redirect response missing Location header."
            current_url = urljoin(current_url, location)
            continue

        try:
            resp.raise_for_status()
            body, read_err = _read_limited_body(resp, max_bytes)
        except Exception as exc:
            return "", f"HTTP error for {current_url}: {exc}"
        finally:
            resp.close()

        return body, read_err

    return "", "Too many redirects while fetching target URL."

