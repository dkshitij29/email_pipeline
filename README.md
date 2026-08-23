# Email Pipeline — Job Application Tracker

Automated pipeline that fetches emails from Gmail, classifies them using a local LLM (Ollama), stores everything in PostgreSQL, and provides a Streamlit dashboard for tracking job applications.

## Architecture

```
Gmail  -->  Apps Script API  -->  extract.py  -->  raw_emails.json
                                                        |
                                                   classify.py  (Ollama LLM)
                                                        |
                                                   classified_emails.json
                                                        |
                                                   load_db.py  -->  PostgreSQL
                                                                       |
                                                              dashboard.py (Streamlit)
                                                              bot_helper.py (CLI)
```

## Files

| File | Purpose |
|---|---|
| `pipeline.py` | Main orchestrator — runs extract, classify, load in sequence |
| `extract.py` | Phase 1: Fetches emails from Gmail via Google Apps Script endpoint |
| `classify.py` | Phase 2: Pre-filters and classifies emails using Ollama (llama3.1:8b) |
| `load_db.py` | Phase 3: Loads raw emails + classifications into PostgreSQL, builds application records |
| `sync.py` | Smart sync — fetches only emails since last DB update, classifies, and stores |
| `bot_helper.py` | CLI tool for querying the database (summary, kpi, monthly, search, etc.) |
| `dashboard.py` | Streamlit dashboard with interactive charts and tables |
| `schema.sql` | PostgreSQL table definitions and indexes |
| `config.yaml.example` | Template config — copy to `config.yaml` and fill in credentials |
| `requirements.txt` | Python dependencies |

## Prerequisites

- **Python 3.10+**
- **PostgreSQL** running locally
- **Ollama** with `llama3.1:8b` (for classification only)
- **Google Apps Script** deployment connected to your Gmail (read-only)

## Setup

```bash
# 1. Clone and enter the project
git clone https://github.com/dkshitij29/email_pipeline.git && cd email-pipeline/src

# 2. Create conda environment
conda create -n email-pipeline python=3.11 -y
conda activate email-pipeline

# 3. Install dependencies
pip install -r requirements.txt

# 4. Set up config
cp ../config.yaml.example config.yaml
# Edit config.yaml with your DB password and Apps Script URL

# 5. Set up the database
psql -h localhost -U emailpipeline -d email_tracker -f schema.sql
```

## Usage

### Full pipeline (extract + classify + load)

```bash
conda activate email-pipeline
python pipeline.py all
```

Run individual phases:

```bash
python pipeline.py extract    # Fetch emails from Gmail
python pipeline.py classify   # Classify with Ollama (requires ollama serve)
python pipeline.py load       # Load into PostgreSQL
```

### Sync new emails (recommended for regular updates)

```bash
python sync.py              # Auto-detect: fetches from last email date in DB to today
python sync.py --days 7     # Force: sync last 7 days regardless of DB state
python sync.py --dry-run    # Preview what would be fetched without writing to DB
```

This is the main way to keep your data up to date. It:
1. Checks the most recent email date in your DB
2. Fetches all emails from that date to today (with pagination)
3. Classifies new ones with Ollama
4. Stores everything in PostgreSQL

Requires `ollama serve` running with `llama3.1:8b`.

### CLI queries

```bash
python bot_helper.py summary            # Overview
python bot_helper.py kpi                # Detailed KPIs and funnel
python bot_helper.py monthly            # Per-month breakdown (applied, rejected, ghosted, responded)
python bot_helper.py recent 20          # 20 most recent applications
python bot_helper.py status rejected    # List all rejected applications
python bot_helper.py search Google      # Search by company or role
```

### Dashboard

```bash
streamlit run dashboard.py --server.headless true
# Opens at http://localhost:8501
```

The dashboard includes:
- KPI cards (total, response rate, rejections, ghosted, interviews, offers)
- Monthly stacked bar chart by status
- Application funnel visualization
- Status donut chart and top companies
- Response rate trend over time
- Interactive monthly breakdown table
- Searchable recent applications table

## Database Schema

**`raw_emails`** — Every email fetched from Gmail (id, subject, from, date, snippet, etc.)

**`classified_emails`** — Classification result per email (category, company, role, confidence)

**`applications`** — Aggregated per unique (company, role) pair with status tracking

**`application_emails`** — Join table linking applications to their emails

### Email Categories

| Category | Description |
|---|---|
| `rejection` | Application was rejected |
| `application_confirmation` | Application received confirmation |
| `interview_invite` | Interview or call invitation |
| `follow_up_hr` | HR/recruiter follow-up |
| `offer` | Job offer |
| `assessment` | Coding test or assessment request |
| `outreach_sent` | Email sent by you to a recruiter |
| `not_job_related` | Not a job application email |

### Application Statuses

`applied` -> `in_progress` -> `interviewing` -> `offered`  
`applied` -> `rejected`  
`applied` (no response = ghosted)

## Notes

- `config.yaml` contains credentials and is gitignored. Use `config.yaml.example` as a template.
- `data/` directory contains raw JSON dumps and is gitignored (large files with personal email data).
- The Apps Script endpoint is **read-only** — it cannot send emails.
- Classification uses pre-filters first (sender patterns, subject regex) to skip obvious non-job emails, then sends uncertain ones to Ollama. This saves ~60% of LLM calls.
- Both `extract.py` and `classify.py` support **resuming** — they skip already-processed items if you re-run them.
