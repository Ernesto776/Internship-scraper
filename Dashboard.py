"""Interactive Streamlit UI for the Internship Tracker & Analytics app."""

import time
import warnings
import pandas as pd
import plotly.express as px
import streamlit as st
from api_key_guide import (
    build_api_guide_css,
    get_api_key_guide,
    render_api_guide_html,
)
from config import (
    APPLICATION_STATUSES,
    DEMO_BANNER_UNVERIFIED,
    DEMO_BANNER_VERIFIED,
    PRESET_DEMO_URLS,
    is_demo_mode,
    sync_streamlit_secrets,
)
from db import (
    get_connection,
    get_scraper_status,
    init_db,
    set_scraper_status,
    update_posting_tracking_batch,
)
from demo_service import (
    check_cooldown,
    filter_postings_df,
    get_initial_demo_postings,
    get_source_options,
    postings_to_dataframe,
    request_email_verification,
    scrape_demo_urls,
    search_aggregator_jobs,
    send_verified_demo_alert,
)
from email_verifier import verify_magic_token, verify_otp_code
from job_api_clients import (
    ADZUNA_COUNTRIES,
    AGGREGATOR_PROVIDERS,
    JSEARCH_DATE_FILTERS,
)
from Scraper import process_and_notify
from tracker_service import (
    apply_tracker_updates,
    export_postings_csv,
    import_postings_csv,
    summarize_tracker_counts,
)

st.set_page_config(page_title="Internship Tracker & Analytics", layout="wide")


# Safely syncs allowlisted Streamlit secrets into env vars on startup.
def _load_streamlit_secrets():
    """Loads st.secrets lazily without failing when absent locally."""
    try:
        sync_streamlit_secrets(st.secrets)
    except Exception:
        return


_load_streamlit_secrets()

# Paste inline <svg>...</svg> markup into any slot below to display custom
# icons once ready.
SVG_ICON_PLACEHOLDERS = {
    "verified_badge": "",
    "guest_badge": "",
    "active_badge": "",
    "paused_badge": "",
    "email_alert": "",
    "send_verification": "",
    "verify_code": "",
    "search_scrape": "",
    "clear_results": "",
    "save_settings": "",
    "run_check": "",
    "export_csv": "",
    "import_csv": "",
    "api_search": "",
}


# Renders an optional inline SVG icon above a sidebar control when provided.
def _render_svg_slot(icon_key):
    """Renders custom inline SVG markup if configured in placeholders."""
    svg_markup = SVG_ICON_PLACEHOLDERS.get(icon_key, "").strip()
    if svg_markup:
        st.sidebar.markdown(svg_markup, unsafe_allow_html=True)


# Renders the sidebar status line with an optional SVG badge placeholder.
def _render_sidebar_status(icon_key, status_label):
    """Displays status text alongside an optional inline SVG icon."""
    svg_markup = SVG_ICON_PLACEHOLDERS.get(icon_key, "").strip()
    if svg_markup:
        st.sidebar.markdown(
            f"{svg_markup} **Status:** {status_label}",
            unsafe_allow_html=True,
        )
    else:
        st.sidebar.markdown(f"**Status:** {status_label}")


# Checks whether the PostgreSQL job_postings table has zero rows.
def is_db_empty():
    """Returns True if the job_postings table is empty or unreadable."""
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM job_postings;")
        count = cursor.fetchone()[0]
        cursor.close()
        conn.close()
        return count == 0
    except Exception as e:
        print(f"Error checking DB row count: {e}")
        return True


# Initializes per-visitor session storage for public demo runs.
def _init_demo_session():
    """Seeds demo postings, verification keys, and cooldown timestamps."""
    defaults = {
        "demo_postings": get_initial_demo_postings,
        "last_scrape_ts": lambda: 0.0,
        "last_alert_ts": lambda: 0.0,
        "verified_email": lambda: "",
        "pending_verification": lambda: None,
    }
    for key, factory in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = factory()


# Processes an incoming ?verify_token=... query parameter if present.
def _process_query_verification():
    """Verifies email ownership when a visitor opens a magic link."""
    token = st.query_params.get("verify_token")
    if not token:
        return
    if isinstance(token, list):
        token = token[0] if token else ""

    ok, verified_addr, msg = verify_magic_token(token)
    if ok:
        st.session_state["verified_email"] = verified_addr
        st.session_state["pending_verification"] = None
        st.session_state["verify_notice"] = ("success", msg)
    else:
        st.session_state["verify_notice"] = ("error", msg)

    st.query_params.clear()


# Displays any saved verification or scrape feedback in the sidebar.
def _show_sidebar_feedback():
    """Renders stored verification and scrape notices after reruns."""
    verify_notice = st.session_state.pop("verify_notice", None)
    if verify_notice:
        level, text = verify_notice
        if level == "success":
            st.sidebar.success(text)
        else:
            st.sidebar.error(text)

    feedback = st.session_state.pop("demo_feedback", None)
    if not feedback:
        return
    added, notices, alert_msg = feedback
    if added > 0:
        st.sidebar.success(
            f"Added {added} new posting(s) to this session."
        )
    if alert_msg:
        st.sidebar.info(alert_msg)
    for note in notices:
        st.sidebar.warning(note)


# Handles sending a 6-digit code and verification link to a visitor email.
def _handle_send_verification(email_input):
    """Triggers verification email delivery and updates pending challenge."""
    with st.spinner("Sending verification email..."):
        ok, challenge, msg = request_email_verification(email_input)
    if ok:
        st.session_state["pending_verification"] = challenge
        st.session_state["verify_notice"] = ("success", msg)
    else:
        st.session_state["verify_notice"] = ("error", msg)
    st.rerun()


# Handles 6-digit OTP submission from the sidebar verification form.
def _handle_code_verification(code_input):
    """Validates submitted 6-digit code and unlocks verified session."""
    challenge = st.session_state.get("pending_verification")
    ok, updated_challenge, msg = verify_otp_code(challenge, code_input)
    st.session_state["pending_verification"] = updated_challenge
    if ok:
        st.session_state["verified_email"] = challenge["email"]
        st.session_state["verify_notice"] = ("success", msg)
    else:
        st.session_state["verify_notice"] = ("error", msg)
    st.rerun()


# Renders email verification and verified alert controls in demo sidebar.
def _render_demo_email_section():
    """Shows either verification flow or unlocked alert controls."""
    st.sidebar.subheader("Email Alerts & Verification")
    verified_email = st.session_state.get("verified_email", "")

    if verified_email:
        st.sidebar.success(f"Verified: {verified_email}")
        st.sidebar.checkbox(
            "Auto-email new scraped postings",
            value=True,
            key="demo_auto_email",
        )
        _render_svg_slot("email_alert")
        if st.sidebar.button("Email Current Results Now"):
            ok, new_ts, msg = send_verified_demo_alert(
                st.session_state["demo_postings"],
                verified_email,
                st.session_state.get("last_alert_ts", 0.0),
            )
            st.session_state["last_alert_ts"] = new_ts
            level = "success" if ok else "error"
            st.session_state["verify_notice"] = (level, msg)
            st.rerun()
        if st.sidebar.button("Sign Out / Change Email"):
            st.session_state["verified_email"] = ""
            st.session_state["pending_verification"] = None
            st.rerun()
        return

    email_input = st.sidebar.text_input(
        "Email address to verify:",
        placeholder="you@example.com",
        help="Receive a 6-digit code and link to unlock email alerts.",
    )
    _render_svg_slot("send_verification")
    if st.sidebar.button("Send Verification Code & Link"):
        _handle_send_verification(email_input)

    if st.session_state.get("pending_verification"):
        code_input = st.sidebar.text_input(
            "Enter 6-digit code:",
            placeholder="123456",
            max_chars=6,
        )
        _render_svg_slot("verify_code")
        if st.sidebar.button("Verify Code"):
            _handle_code_verification(code_input)


# Executes a rate-limited demo scrape and optionally emails new postings.
def _handle_demo_scrape(urls_input):
    """Scrapes URLs in memory, triggers verified alerts, and refreshes."""
    allowed, remaining = check_cooldown(
        st.session_state.get("last_scrape_ts", 0.0)
    )
    if not allowed:
        st.sidebar.warning(
            f"Please wait {remaining}s before running another scrape."
        )
        return

    with st.spinner("Searching target site..."):
        updated, added, new_rows, notices = scrape_demo_urls(
            urls_input, st.session_state["demo_postings"]
        )
    st.session_state["demo_postings"] = updated
    st.session_state["last_scrape_ts"] = time.time()

    alert_msg = _maybe_send_auto_alert(new_rows)
    st.session_state["demo_feedback"] = (added, notices, alert_msg)
    st.rerun()


# Sends an automatic alert for newly scraped rows when verified & enabled.
def _maybe_send_auto_alert(new_rows):
    """Delivers alert email for new_rows if session is verified."""
    verified_email = st.session_state.get("verified_email", "")
    auto_send = st.session_state.get("demo_auto_email", True)
    if not new_rows or not verified_email or not auto_send:
        return ""
    ok, new_ts, msg = send_verified_demo_alert(
        new_rows,
        verified_email,
        st.session_state.get("last_alert_ts", 0.0),
    )
    if ok:
        st.session_state["last_alert_ts"] = new_ts
    return msg


# Renders sidebar site-search and email controls for public demo mode.
def _render_demo_sidebar():
    """Displays verification status, email controls, and site scraping."""
    st.sidebar.title("Demo Control Panel")
    verified_email = st.session_state.get("verified_email", "")
    badge_key = "verified_badge" if verified_email else "guest_badge"
    status_text = "VERIFIED ACCESS" if verified_email else "GUEST DEMO"
    _render_sidebar_status(badge_key, status_text)
    _show_sidebar_feedback()
    st.sidebar.markdown("---")

    _render_demo_email_section()
    st.sidebar.markdown("---")

    st.sidebar.subheader("Search Target Websites")
    preset_label = st.sidebar.selectbox(
        "Quick-fill compatible site:",
        options=list(PRESET_DEMO_URLS.keys()),
    )
    preset_url = PRESET_DEMO_URLS[preset_label]
    target_urls = st.sidebar.text_area(
        "Website URL(s) to Search (one per line):",
        value=preset_url,
        placeholder="https://github.com/SimplifyJobs/Summer2027-Internships",
        height=100,
        help=(
            "Supports GitHub repos, Greenhouse, Lever, Ashby, JSON-LD, "
            "and HTML tables."
        ),
    )

    _render_svg_slot("search_scrape")
    if st.sidebar.button("Search & Scrape Site"):
        _handle_demo_scrape(target_urls)

    _render_svg_slot("clear_results")
    if st.sidebar.button("Clear Session Results"):
        st.session_state["demo_postings"] = get_initial_demo_postings()
        st.session_state.pop("demo_feedback", None)
        st.rerun()

    st.sidebar.markdown("---")
    _render_demo_aggregator_section()
    st.sidebar.markdown("---")
    _render_demo_persistence_section()


# Executes a rate-limited BYO-key aggregator search and updates session state.
def _handle_aggregator_search(provider, query, location, credentials, options):
    """Queries JSearch or Adzuna via BYO key and refreshes dashboard."""
    allowed, remaining = check_cooldown(
        st.session_state.get("last_scrape_ts", 0.0)
    )
    if not allowed:
        st.sidebar.warning(
            f"Please wait {remaining}s before running another search."
        )
        return

    with st.spinner("Searching job aggregator API..."):
        updated, added, new_rows, err = search_aggregator_jobs(
            provider,
            query,
            location,
            credentials,
            st.session_state["demo_postings"],
            options=options,
        )
    if err:
        st.session_state["demo_feedback"] = (0, [err], "")
        st.rerun()

    st.session_state["demo_postings"] = updated
    st.session_state["last_scrape_ts"] = time.time()
    alert_msg = _maybe_send_auto_alert(new_rows)
    st.session_state["demo_feedback"] = (added, [], alert_msg)
    st.rerun()


# Renders the circular blue '?' help toggle and provider setup card.
def _render_byo_api_help(provider_label):
    """Displays toggleable API key instructions matching BYO-AI style."""
    help_open = st.session_state.get("byo_api_help_open", False)
    st.markdown(build_api_guide_css(help_open), unsafe_allow_html=True)

    col_title, col_help = st.columns([5, 1], vertical_alignment="center")
    with col_title:
        st.markdown("**BYO API Key Setup**")
    with col_help:
        if st.button(
            "?",
            key="byo_api_help_btn",
            help="Show instructions for getting API keys",
        ):
            st.session_state["byo_api_help_open"] = not help_open
            st.rerun()

    if st.session_state.get("byo_api_help_open", False):
        guide = get_api_key_guide(provider_label)
        st.markdown(render_api_guide_html(guide), unsafe_allow_html=True)


# Renders BYO-API-key search controls for LinkedIn, Indeed, and Glassdoor.
def _render_demo_aggregator_section():
    """Displays JSearch and Adzuna search inputs using visitor API keys."""
    label = "Job Aggregator Search (BYO API Key)"
    with st.sidebar.expander(label, expanded=False):
        active_provider = st.session_state.get(
            "byo_api_provider", AGGREGATOR_PROVIDERS[0]
        )
        _render_byo_api_help(active_provider)
        st.caption(
            "Search LinkedIn, Indeed, and Glassdoor via your own API key. "
            "Keys stay in memory only and are never saved."
        )
        provider = st.selectbox(
            "Aggregator provider:",
            options=list(AGGREGATOR_PROVIDERS),
            key="byo_api_provider",
        )
        credentials = {}
        options = {}
        if "Adzuna" in provider:
            credentials["adzuna_app_id"] = st.text_input("Adzuna App ID")
            credentials["adzuna_app_key"] = st.text_input(
                "Adzuna App Key", type="password"
            )
            options["country"] = st.selectbox(
                "Country:", options=list(ADZUNA_COUNTRIES)
            )
        else:
            credentials["rapidapi_key"] = st.text_input(
                "RapidAPI Key (JSearch)", type="password"
            )
            options["date_posted"] = st.selectbox(
                "Date posted:", options=list(JSEARCH_DATE_FILTERS)
            )
            options["internships_only"] = st.checkbox(
                "API Internships Only", value=True
            )

        api_query = st.text_input(
            "Job search query:",
            placeholder="software engineer intern",
        )
        api_location = st.text_input(
            "Location (optional):",
            placeholder="New York, NY or Remote",
        )
        _render_svg_slot("api_search")
        if st.button("Search Job API"):
            _handle_aggregator_search(
                provider, api_query, api_location, credentials, options
            )


# Renders CSV export and import controls for cross-session persistence.
def _render_demo_persistence_section():
    """Lets demo visitors save and reload tracked postings via CSV."""
    st.sidebar.subheader("Session Persistence (CSV)")
    postings = st.session_state.get("demo_postings", [])
    csv_bytes = export_postings_csv(postings)
    _render_svg_slot("export_csv")
    st.sidebar.download_button(
        "Download Tracked CSV",
        data=csv_bytes,
        file_name="internship_tracker.csv",
        mime="text/csv",
        disabled=not postings,
    )

    _render_svg_slot("import_csv")
    uploaded = st.sidebar.file_uploader(
        "Restore Saved CSV",
        type=["csv"],
        key="demo_csv_upload",
    )
    if uploaded is not None and st.sidebar.button("Import CSV"):
        merged, added, updated_cnt, err = import_postings_csv(
            uploaded.getvalue(), postings
        )
        if err:
            st.session_state["verify_notice"] = ("error", err)
        else:
            st.session_state["demo_postings"] = merged
            st.session_state["verify_notice"] = (
                "success",
                f"Imported {added} new, updated {updated_cnt} posting(s).",
            )
        st.rerun()


# Renders the full production sidebar backed by PostgreSQL settings.
def _render_prod_sidebar():
    """Displays scraper toggle, target URLs, and email settings."""
    st.sidebar.title("Control Panel")
    current_status = get_scraper_status("scraper_status", "active")
    is_active = current_status == "active"

    badge_key = "active_badge" if is_active else "paused_badge"
    status_text = "ACTIVE" if is_active else "PAUSED"
    _render_sidebar_status(badge_key, status_text)
    label = "Pause Notifications" if is_active else "Resume Scraper"
    if st.sidebar.button(label):
        new_status = "paused" if is_active else "active"
        set_scraper_status("scraper_status", new_status)
        st.sidebar.info(f"Status changed to {new_status.upper()}!")
        st.rerun()

    st.sidebar.markdown("---")

    with st.sidebar.expander("Settings & Configurations", expanded=True):
        current_urls = get_scraper_status("target_urls", "")
        current_email = get_scraper_status("receiver_email", "")

        updated_urls = st.text_area(
            "Target URLs (One link per line):",
            value=current_urls,
            placeholder="https://example.com/target-page",
            height=120,
            help="Paste internship URLs here.",
        )

        updated_email = st.text_input(
            "Alert receiver email",
            value=current_email,
            placeholder="your_email@example.com",
            help="Input email that will be alerted here.",
        )

        _render_svg_slot("save_settings")
        if st.button("Save Settings"):
            set_scraper_status("target_urls", updated_urls.strip())
            set_scraper_status("receiver_email", updated_email.strip())
            st.success(
                "Settings updated! Changes apply on the next run."
            )
            st.rerun()

    _render_svg_slot("run_check")
    if st.sidebar.button("Run Scraping Check Now"):
        with st.spinner("Scraping the inserted URLs..."):
            process_and_notify()
            st.cache_data.clear()
            st.sidebar.success("Check completed! Dashboard refreshed.")
            st.rerun()


# Fetches job postings from PostgreSQL with short-lived Streamlit caching.
@st.cache_data(ttl=60)
def load_data():
    """Loads job postings from PostgreSQL for production mode."""
    try:
        conn = get_connection()
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=UserWarning)
            df = pd.read_sql_query("SELECT * FROM job_postings", conn)
        conn.close()

        if not df.empty and "scraped_at" in df.columns:
            df["scraped_at"] = pd.to_datetime(df["scraped_at"]).dt.strftime(
                "%Y-%m-%d %H:%M:%S"
            )
        return df
    except Exception as e:
        print(f"Error reading from PostgreSQL: {e}")
        return pd.DataFrame(
            columns=[
                "id",
                "company",
                "title",
                "location",
                "salary",
                "status",
                "notes",
                "description",
                "date_added",
                "link",
                "source_url",
                "scraped_at",
            ]
        )


# Renders interactive search, keyword, site, and status filters.
def _render_search_controls(df):
    """Lets visitors filter by keywords, descriptions, site, and status."""
    col_search, col_site, col_status = st.columns([2, 1, 1])
    with col_search:
        query = st.text_input(
            "Search postings",
            placeholder=(
                "Search title, description, company, salary, or notes..."
            ),
        )
    with col_site:
        source_choice = st.selectbox(
            "Filter by site",
            options=get_source_options(df),
        )
    with col_status:
        status_choice = st.selectbox(
            "Filter by status",
            options=["All Statuses"] + list(APPLICATION_STATUSES),
        )

    col_inc, col_exc = st.columns(2)
    with col_inc:
        included_keywords = st.text_input(
            "Included keywords (comma-separated)",
            placeholder="e.g. software engineer, computer science, python",
            help=(
                "Keeps postings matching these keywords in title, "
                "description, company, or location."
            ),
        )
    with col_exc:
        excluded_keywords = st.text_input(
            "Excluded title keywords (comma-separated)",
            placeholder="e.g. marketer, hr, business, sales",
            help="Hides postings whose job title contains any of these terms.",
        )

    col_f1, col_f2, col_f3 = st.columns(3)
    with col_f1:
        hide_applied = st.checkbox("Hide Applied & Rejected", value=False)
    with col_f2:
        internships_only = st.checkbox("Internships Only", value=False)
    with col_f3:
        match_all_keywords = st.checkbox(
            "Match all included keywords", value=False
        )

    return filter_postings_df(
        df,
        query=query,
        source_filter=source_choice,
        status_filter=status_choice,
        hide_applied=hide_applied,
        internships_only=internships_only,
        included_keywords=included_keywords,
        excluded_keywords=excluded_keywords,
        match_all_keywords=match_all_keywords,
    )


# Renders top summary KPI cards for the filtered dataset.
def _render_metrics(df):
    """Displays total roles, companies, active pipeline, and timestamp."""
    counts = summarize_tracker_counts(df)
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Roles Tracked", len(df))
    unique_companies = df["company"].nunique() if not df.empty else 0
    col2.metric("Unique Companies", unique_companies)
    col3.metric(
        "Applied / Active", f"{counts['applied']} / {counts['active']}"
    )
    has_scraped = not df.empty and "scraped_at" in df.columns
    latest_update = str(df["scraped_at"].max()) if has_scraped else "N/A"
    col4.metric("Latest Update", latest_update)


# Persists edited status and notes back to session state or PostgreSQL.
def _save_table_edits(edited_df, full_df, demo_active):
    """Syncs modified tracking rows to demo session state or database."""
    source_rows = (
        st.session_state["demo_postings"]
        if demo_active
        else full_df.to_dict("records")
    )
    updated, changed = apply_tracker_updates(source_rows, edited_df)
    if not changed:
        return
    if demo_active:
        st.session_state["demo_postings"] = updated
    else:
        update_posting_tracking_batch(changed)
        st.cache_data.clear()
    st.rerun()


# Renders the editable postings table and Plotly Express insights charts.
def _render_table_and_charts(df, full_df=None, show_source=False):
    """Displays editable tracker table and company/location charts."""
    if df.empty:
        st.info(
            "No internship postings loaded yet. Select or enter a website "
            "URL in the sidebar and click 'Search & Scrape Site'."
        )
        return

    st.subheader("Recent Internship Postings")
    display_cols = [
        "company",
        "title",
        "salary",
        "location",
        "status",
        "notes",
        "date_added",
        "link",
    ]
    if show_source:
        display_cols.append("source_url")
    available_cols = [c for c in display_cols if c in df.columns]
    table_df = df[available_cols].copy()
    if "salary" in table_df.columns:
        table_df["salary"] = (
            table_df["salary"].fillna("").replace("", "Not Listed")
        )

    readonly_cols = [
        col for col in available_cols if col not in ("status", "notes")
    ]
    edited_df = st.data_editor(
        table_df,
        key="tracker_editor",
        hide_index=True,
        disabled=readonly_cols,
        column_config={
            "salary": st.column_config.TextColumn("Salary"),
            "status": st.column_config.SelectboxColumn(
                "Status",
                options=list(APPLICATION_STATUSES),
                required=True,
            ),
            "notes": st.column_config.TextColumn("Notes"),
            "link": st.column_config.LinkColumn(
                "Apply Link", display_text="Apply"
            ),
            "date_added": st.column_config.TextColumn("Date Posted"),
            "source_url": st.column_config.TextColumn("Source Site"),
        },
        width="stretch",
    )
    _save_table_edits(
        edited_df, full_df if full_df is not None else df, show_source
    )
    _render_description_viewer(df)

    st.subheader("Hiring Insights & Metrics")
    col_left, col_right = st.columns(2)

    with col_left:
        top_companies = df["company"].value_counts().head(10).reset_index()
        top_companies.columns = ["Company", "Openings"]
        fig1 = px.bar(
            top_companies,
            x="Company",
            y="Openings",
            title="Top Companies by Openings",
        )
        st.plotly_chart(fig1, width="stretch")

    with col_right:
        top_locations = df["location"].value_counts().head(10).reset_index()
        top_locations.columns = ["Location", "Count"]
        fig2 = px.pie(
            top_locations,
            names="Location",
            values="Count",
            title="Geographic Distribution",
        )
        st.plotly_chart(fig2, width="stretch")


# Renders an expandable role description viewer for filtered postings.
def _render_description_viewer(df):
    """Displays full extracted job description and requirements on demand."""
    if df.empty or "description" not in df.columns:
        return
    with_desc = df[df["description"].fillna("").str.strip() != ""]
    if with_desc.empty:
        return

    with st.expander("Inspect Role Description & Requirements", expanded=False):
        options = list(with_desc.index)
        selected_idx = st.selectbox(
            "Select a role to view full description:",
            options=options,
            format_func=lambda idx: (
                f"{with_desc.loc[idx, 'company']} - "
                f"{with_desc.loc[idx, 'title']} "
                f"({with_desc.loc[idx, 'location']})"
            ),
        )
        row = with_desc.loc[selected_idx]
        st.markdown(f"**Apply Link:** {row['link']}")
        st.write(row["description"])


# Initializes production database and triggers cold-boot scrape if empty.
def _init_prod_session():
    """Initializes PostgreSQL schema and seeds an empty database once."""
    init_db()
    if "scraper_thread_started" in st.session_state:
        return
    st.session_state["scraper_thread_started"] = True
    if is_db_empty():
        with st.spinner("First boot detected! Initializing database!"):
            process_and_notify()


# Renders the status banner at the top of the demo dashboard.
def _render_demo_banner():
    """Shows guest vs. verified status banner in public demo mode."""
    if st.session_state.get("verified_email"):
        st.success(DEMO_BANNER_VERIFIED)
    else:
        st.info(DEMO_BANNER_UNVERIFIED)


# Main application entrypoint coordinating demo and production flows.
def main():
    """Renders the Internship Tracker & Analytics dashboard."""
    demo_active = is_demo_mode()

    if demo_active:
        _init_demo_session()
        _process_query_verification()
        _render_demo_sidebar()
    else:
        _init_prod_session()
        _render_prod_sidebar()

    st.sidebar.markdown("---")
    st.title("Software Engineer Internship Tracker & Analytics")

    if demo_active:
        _render_demo_banner()

    try:
        raw_df = (
            postings_to_dataframe(st.session_state["demo_postings"])
            if demo_active
            else load_data()
        )
        filtered_df = _render_search_controls(raw_df)
        _render_metrics(filtered_df)
        st.markdown("---")
        _render_table_and_charts(
            filtered_df, full_df=raw_df, show_source=demo_active
        )
    except Exception as e:
        st.error(f"Error loading dashboard: {e}")


main()
