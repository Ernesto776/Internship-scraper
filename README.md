# Automated Internship Tracker & Analytics

An automated, full-stack monitoring system that scrapes internship postings or other types of job postings, persists records to a cloud PostgreSQL database, alerts users via automated email summaries by automatically checking every 15 minutes, and displays trends on an interactive Streamlit dashboard.

---

## Architecture & Features

- **Automated Web Scraper:** Crawls target internship posting URLs and parses structured job details.
- **GitHub Actions Scheduled Worker:** Runs serverless background scraping tasks every 15 minutes on a cron schedule without keeping local servers active.
- **Render PostgreSQL Database:** Manages relational persistence, tracking active settings and deduplicating job postings based on company, role, and location.
- **Interactive Streamlit Dashboard:** Visualizes company hiring trends, geographic distributions, and tracked positions with direct application links.
- **Custom Email Alerts:** Triggers HTML-formatted email alerts to specified recipients whenever brand-new positions are detected.
- **Dynamic Control Panel:** Allows toggling scraper status, updating target source URLs, and modifying alert recipient emails directly from the UI.

---

## Tech Stack

- **Frontend / Dashboard:** Streamlit, Plotly Express, Pandas
- **Scraper & Logic:** Python, BeautifulSoup4, Requests
- **Database:** PostgreSQL (`psycopg2`)
- **Automation / CI/CD:** GitHub Actions (Cron Workflow)
- **Deployment:** Render (Database & Web Service)
- **Alerting:** SMTP (`smtplib`, `email.mime`)

---

## Environment Variables

Create a `.env` file in the project root directory with the following configuration:

`.env`
- DATABASE_URL=postgresql://user:password@host:port/dbname?sslmode=require
- ALERT_EMAIL=your_sender_email@gmail.com
- ALERT_PASSWORD=your_gmail_app_password
- ALERT_RECEIVER=your_recipient_email@example.com
- TARGET_URLS=[https://example.com/job-board-1,https://example.com/job-board-2](https://example.com/job-board-1,https://example.com/job-board-2)

---

## Setup

### Do first (Sender Email)

- Two email accounts are needed (A sender and receiver)
- If the sending account is a gmail, it is recommended to use an app password, don't insert your actual password (2-Factor Authentication required) [https://myaccount.google.com/apppasswords].

### Render (For GUI and Postgres database) [https://render.com/]

1. Create a free account
2. Create a project and name it, then create a new Postgres, just change the membership to free (unless you need more storage)
3. When completed, click the `Connect` button, use the internal URL for the Render `DATABASE_URL` and the external URL for the Github `DATABASE_URL`

4. Create a web service and use the github link to insert in the `Public Git Repository`
5. insert [streamlit run Dashboard.py --server.port $PORT --server.address 0.0.0.0] in the Start Command
6. Choose free option (or not, if you got money like that)
7. Choose `Add from .env` (Scroll up to `## Environment Variables`)

### Github automation
1. Fork the repository
2. To begin the automation process go to Settings > Secrets and Variables > Actions
3. Click the `New Repository Secret` button and insert the key (example: `ALERT_EMAIL`), and the value (example: exampleEmail@email.com), one at a time (Do this for the ALERT_EMAIL, ALERT_PASSWORD, ALERT_RECEIVER, and DATABASE_URL [use external database URL])
4. Once completed, to go run go to, Actions > Automated Internship Scraper > Run Workflow > Run Workflow

If you want to visit the GUI version visit the Render website and in your project go to the web service created earlier and hit the purple url link or you can also go to Manual Deploy > Deploy latest commit

---

### How Spam Protection & Email Verification Work
- **Guest Access:** Visitors can immediately search/scrape compatible public HTML table boards and inspect results + Plotly graphs in their session (`st.session_state`).
- **Ownership Verification (Code + Link):** Entering an email sends a single verification message containing both a **6-digit one-time code** and a **clickable HMAC-signed link** (`?verify_token=...`). Completing either unlocks email alerts for that session.
- **Abuse Controls:** Verification sends are throttled by per-email cooldowns and sliding-window caps, codes expire after 10 minutes (`5` max attempts), verification links are single-use, outbound scrape URLs are validated by `url_guard.py` against SSRF, and alert email fields are HTML-escaped.
- **Streamlit Secrets:** On Streamlit Community Cloud, set `DEMO_MODE = "true"`, `ALERT_EMAIL`, `ALERT_PASSWORD` (16-character Gmail App Password without spaces), `APP_BASE_URL`, and `VERIFICATION_SECRET` in **App settings -> Secrets**. Only allowlisted keys are synced from `st.secrets`.
- **Supported Career Boards:** GitHub internship README repositories, Greenhouse (`boards.greenhouse.io` / `job-boards.greenhouse.io`), Lever (`jobs.lever.co`), Ashby (`jobs.ashbyhq.com`), embedded ATS career pages, Schema.org `JobPosting` JSON-LD, and static HTML/Markdown job tables.
- **LinkedIn, Indeed, Glassdoor & Handshake:** Handshake requires university SSO login and cannot be scraped directly. LinkedIn, Indeed, and Glassdoor block unauthenticated scraping; visitors can search aggregated listings from those boards via **Job Aggregator Search (BYO API Key)** using their own **JSearch (RapidAPI)** or **Adzuna API v1** key (kept in memory only).
- **Keyword & Description Search:** Filter by comma-separated **Included Keywords** (matching title, description, company, or location), **Excluded Title Keywords**, **Internships Only**, and **Status** (`New`, `Saved`, `Applied`, `Interview`, `Rejected`, `Offer`), with CSV export/import in `DEMO_MODE`.