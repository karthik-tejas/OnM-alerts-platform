# O&M & Tender Daily Alerts Platform

A modular Python application that monitors Operation & Maintenance (O&M) news, project announcements, and government/private tenders across India and global markets, and sends a daily morning HTML digest via [Resend](https://resend.com).

## Features

- **Multi-region Google News RSS Monitoring**: Searches both India (`en-IN`) and Global (`en-US`) Google News RSS editions for every configured keyword and modifier combination.
- **Modular Source Architecture**: Built around an abstract `NewsSource` base class (`sources/base.py`) so additional news or tender APIs can be plugged in via `sources/__init__.py` without modifying `main.py`.
- **Smart Deduplication & Sorting**: Normalizes titles and URLs across queries and editions, and sorts all updates in a single flat list by most recent first.
- **Outlook-Compatible HTML Digest**: Generates a clean, single-column, inline-CSS email featuring clickable headlines, source name, IST publication time, and keyword badges.
- **Dry-Run Preview Mode**: Generates `preview.html` locally without requiring `RESEND_API_KEY` or sending an email.
- **Automated Daily Delivery**: Includes a GitHub Actions workflow triggered daily at **8:00 AM IST** via `workflow_dispatch` (e.g., `cron-job.org`) to avoid GitHub cron queue delays.

## Project Structure

```text
.
├── .env.example
├── .github/
│   └── workflows/
│       └── daily_alert.yml
├── .gitignore
├── config.json
├── emailer.py
├── main.py
├── README.md
├── requirements.txt
└── sources/
    ├── __init__.py
    ├── base.py
    └── google_news.py
```

## Configuration (`config.json`)

Edit `config.json` to customize recipients, keywords, modifiers, lookback window, or enabled sources with zero code changes:

- `recipient_emails`: List of email addresses to receive the daily digest.
- `sender_email`: Sender identity (e.g., `"O&M Alerts <onboarding@resend.dev>"` for Resend sandbox testing, or a verified domain address in production).
- `email_subject_prefix`: Prefix for the email subject; the current IST date is appended automatically.
- `keywords`: Primary phrases to search (e.g., `"Maintenance"`, `"Operations"`, `"Preventive Maintenance"`).
- `sector_filters`: Required sector or operating-model clauses combined with each keyword (e.g., solar/renewables or PPP/BOT/government).
- `query_modifiers`: Modifiers combined with each keyword (use `""` for an unmodified search).
- `exclude_keywords`: Noise terms blocked using Google News's minus operator (and filtered client-side), kept within Google's 32-word query limit.
- `rss_feeds`: Optional list of specialized RSS feed URLs (e.g., Saur Energy, PV Magazine India, ET EnergyWorld) filtered locally by `keywords` and `exclude_keywords`.
- `lookback_hours`: Time window in hours (default `24`).
- `max_results_per_query`: Maximum RSS entries read per query/edition or feed.
- `enabled_sources`: List of source keys registered in `sources/__init__.py`.

## Local Setup & Testing

1. **Create and activate a virtual environment:**

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```

2. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

3. **Test locally with `--dry-run` (no API key needed):**

   ```bash
   python main.py --dry-run
   ```

   This fetches live RSS results, deduplicates them, writes `preview.html`, and prints a summary in your terminal. Open `preview.html` in any browser to inspect the email layout.

4. **Send a real test email locally:**

   ```bash
   cp .env.example .env
   ```

   Edit `.env` and add your Resend API key (`RESEND_API_KEY=re_...`), update `recipient_emails` in `config.json`, then run:

   ```bash
   python main.py
   ```

## GitHub Actions Deployment

1. Push this repository to GitHub.
2. Open **Settings → Secrets and variables → Actions** in your GitHub repository.
3. Click **New repository secret** and add:
   - Name: `RESEND_API_KEY`
   - Value: your Resend API key (`re_...`)
4. Make sure `config.json` has your desired `recipient_emails` and `sender_email` committed.
5. The workflow `.github/workflows/daily_alert.yml` is triggered via `workflow_dispatch` (configured on `cron-job.org` for **8:00 AM IST** daily to avoid GitHub's native cron queue delays). You can also trigger an immediate run from the **Actions** tab using **Run workflow**.

## Adding a Custom News or Tender Source

1. Create a new module in `sources/` (e.g., `sources/custom_api.py`) implementing a subclass of `NewsSource` from `sources/base.py` that returns `list[Article]`.
2. Register it in `SOURCE_REGISTRY` inside `sources/__init__.py`.
3. Add its key to `enabled_sources` in `config.json`.
