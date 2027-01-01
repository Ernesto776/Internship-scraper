"""Provider-specific setup guides and CSS for BYO API key help UI."""

import html
from job_api_clients import _resolve_provider_key

BRAND_BLUE = "#0f6cbd"
BRAND_BLUE_HOVER = "#115ea3"
PRIVACY_NOTE = (
    "Privacy note: Keys stay in volatile session memory only and clear "
    "when you refresh or close the tab."
)

API_KEY_HELP = {
    "jsearch": {
        "title": "How to Get a JSearch (RapidAPI) Key",
        "summary": (
            "Searches LinkedIn, Indeed, and Glassdoor listings through "
            "RapidAPI with a free monthly Basic tier."
        ),
        "link_label": "Open JSearch on RapidAPI",
        "link_url": (
            "https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch"
        ),
        "steps": (
            "Sign in or create a free RapidAPI account at rapidapi.com.",
            "Open the JSearch API page, select Pricing, and subscribe to "
            "the Basic (Free) plan.",
            "Copy your X-RapidAPI-Key from the Endpoints tab and paste it "
            "into 'RapidAPI Key (JSearch)' below.",
        ),
    },
    "adzuna": {
        "title": "How to Get an Adzuna API Key (Free Tier)",
        "summary": (
            "Official Adzuna job search API. Free developer accounts "
            "receive both an App ID and an App Key."
        ),
        "link_label": "Open Adzuna Developer Portal",
        "link_url": "https://developer.adzuna.com/register",
        "steps": (
            "Register for a free developer account on the Adzuna "
            "Developer Portal.",
            "Open your Applications dashboard to view your App ID and "
            "App Key.",
            "Paste both values below, pick your country, and enter a "
            "search query.",
        ),
    },
}


# Resolves a provider label or short ID to its setup guide metadata.
def get_api_key_guide(provider):
    """Returns structured setup instructions for JSearch or Adzuna."""
    provider_key = _resolve_provider_key(provider)
    if provider_key not in API_KEY_HELP:
        provider_key = "jsearch"
    return API_KEY_HELP[provider_key]


# Builds scoped CSS styling the circular blue '?' button and guide card.
def build_api_guide_css(is_open=False):
    """Returns CSS matching Microsoft-grammar-spellcheck BYO-AI help UI."""
    active_rule = (
        f"outline: 2px solid {BRAND_BLUE}; outline-offset: 1px;"
        if is_open
        else ""
    )
    return (
        "<style>\n"
        ".st-key-byo_api_help_btn button {\n"
        "width: 22px;\n"
        "min-width: 22px;\n"
        "height: 22px;\n"
        "min-height: 22px;\n"
        "padding: 0;\n"
        "border: none;\n"
        "border-radius: 50%;\n"
        f"background-color: {BRAND_BLUE};\n"
        "color: #ffffff;\n"
        "cursor: pointer;\n"
        "display: inline-flex;\n"
        "align-items: center;\n"
        "justify-content: center;\n"
        f"{active_rule}\n"
        "}\n"
        ".st-key-byo_api_help_btn button:hover {\n"
        f"background-color: {BRAND_BLUE_HOVER};\n"
        "color: #ffffff;\n"
        "}\n"
        ".st-key-byo_api_help_btn button p {\n"
        "margin: 0;\n"
        "font-size: 13px;\n"
        "font-weight: 700;\n"
        "line-height: 22px;\n"
        "}\n"
        ".byo-api-guide-card {\n"
        "display: flex;\n"
        "flex-direction: column;\n"
        "gap: 6px;\n"
        "padding: 8px 12px;\n"
        "margin: 4px 0 8px 0;\n"
        "border-radius: 6px;\n"
        "background-color: rgba(15, 108, 189, 0.10);\n"
        f"border: 1px solid {BRAND_BLUE};\n"
        "font-size: 13px;\n"
        "line-height: 1.4;\n"
        "}\n"
        ".byo-api-guide-title {\n"
        "font-weight: 600;\n"
        "font-size: 13px;\n"
        "}\n"
        ".byo-api-guide-steps {\n"
        "margin: 2px 0;\n"
        "padding-left: 18px;\n"
        "}\n"
        ".byo-api-guide-steps li {\n"
        "margin-bottom: 4px;\n"
        "}\n"
        ".byo-api-guide-note {\n"
        "font-size: 11px;\n"
        "opacity: 0.85;\n"
        "}\n"
        "</style>"
    )


# Renders an HTML-escaped setup card matching AiSetupGuide layout.
def render_api_guide_html(guide):
    """Formats a provider guide dict into safe inline HTML for Streamlit."""
    title = html.escape(str(guide.get("title", "")))
    summary = html.escape(str(guide.get("summary", "")))
    link_label = html.escape(str(guide.get("link_label", "")))
    link_url = html.escape(str(guide.get("link_url", "")), quote=True)
    steps_html = "".join(
        f"<li>{html.escape(str(step))}</li>"
        for step in guide.get("steps", ())
    )
    note = html.escape(PRIVACY_NOTE)

    link_html = ""
    if link_url and link_label:
        link_html = (
            f'<a href="{link_url}" target="_blank" '
            f'rel="noopener noreferrer">{link_label}</a>'
        )

    return (
        '<div class="byo-api-guide-card" role="region" '
        f'aria-label="{title}">'
        f'<div class="byo-api-guide-title">{title}</div>'
        f"<div>{summary}</div>"
        f'<ol class="byo-api-guide-steps">{steps_html}</ol>'
        f"{link_html}"
        f'<div class="byo-api-guide-note">{note}</div>'
        "</div>"
    )
