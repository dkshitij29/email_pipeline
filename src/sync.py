#!/usr/bin/env python3
"""Sync: fetch emails since last DB update, classify, and store.

Checks the most recent email date in the database, then fetches all emails
from that date to today via the Apps Script endpoint. Classifies new emails
with Ollama and inserts them into PostgreSQL.

Usage:
  python sync.py              # Auto-detect last update, sync to today
  python sync.py --days 7     # Force sync last 7 days regardless of DB state
  python sync.py --dry-run    # Show what would be fetched without writing to DB
"""

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg2
import requests
import yaml


def load_config():
    config_path = Path(__file__).parent / "config.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def get_connection(config):
    db = config["database"]
    return psycopg2.connect(
        host=db["host"], port=db["port"], dbname=db["name"],
        user=db["user"], password=db["password"],
    )


def get_last_email_date(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT MAX(date) FROM raw_emails")
        result = cur.fetchone()[0]
    return result


def get_existing_ids(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM raw_emails")
        return {row[0] for row in cur.fetchall()}


def fetch_emails(url, query, delay=2):
    """Fetch all emails matching query, handling pagination."""
    all_emails = []
    start = 0
    batch_size = 50
    batch_num = 0

    while True:
        batch_num += 1
        try:
            resp = requests.get(url, params={
                "count": batch_size, "q": query,
                "start": start, "full": "true",
            }, timeout=60)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"  Request failed at start={start}: {e}")
            print("  Retrying in 10s...")
            time.sleep(10)
            continue

        data = resp.json()
        batch = data.get("emails", [])
        all_emails.extend(batch)
        print(f"  Batch {batch_num}: fetched {len(batch)} emails (total so far: {len(all_emails)})")

        if not data.get("hasMore", False) or len(batch) == 0:
            break

        start += batch_size
        time.sleep(delay)

    return all_emails


def classify_email(email, config):
    """Classify a single email using Ollama."""
    from classify import classify_with_ollama, prefilter
    is_job, preset = prefilter(email)
    if is_job is False:
        return {"category": "not_job_related", "company": "", "role": "", "confidence": 0.95}
    if preset == "outreach_sent":
        return {"category": "outreach_sent", "company": "", "role": "", "confidence": 0.8}
    result = classify_with_ollama(email, config)
    return result or {"category": "not_job_related", "company": "", "role": "", "confidence": 0.3}


CATEGORY_TO_STATUS = {
    "offer": "offered",
    "interview_invite": "interviewing",
    "assessment": "interviewing",
    "follow_up_hr": "in_progress",
    "rejection": "rejected",
    "application_confirmation": "applied",
    "outreach_sent": "applied",
}


def store_email(conn, email, classification):
    """Insert one email + classification + application update into the DB."""
    date = None
    if email.get("date"):
        try:
            date = datetime.fromisoformat(email["date"].replace("Z", "+00:00"))
        except ValueError:
            pass

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO raw_emails (id, thread_id, subject, from_address, to_address,
                cc, date, snippet, is_unread, is_starred, labels, message_count)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO NOTHING
        """, (
            email["id"], email.get("threadId", ""), email.get("subject", ""),
            email.get("from", ""), email.get("to", ""), email.get("cc", ""),
            date, email.get("snippet", ""),
            email.get("isUnread", False), email.get("isStarred", False),
            email.get("labels", []), email.get("messageCount", 1),
        ))

        cur.execute("""
            INSERT INTO classified_emails (email_id, category, company, role, confidence, is_prefiltered)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (email_id) DO UPDATE SET
                category = EXCLUDED.category,
                company = EXCLUDED.company,
                role = EXCLUDED.role,
                confidence = EXCLUDED.confidence,
                classified_at = NOW()
        """, (
            email["id"], classification["category"], classification.get("company", ""),
            classification.get("role", ""), classification.get("confidence", 0.5),
            classification.get("is_prefiltered", False),
        ))

    category = classification["category"]
    company = classification.get("company", "")
    if category != "not_job_related" and company:
        role = classification.get("role", "")
        status = CATEGORY_TO_STATUS.get(category, "applied")
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO applications (company, role, current_status,
                    first_contact_date, latest_update_date, email_count)
                VALUES (%s, %s, %s, %s, %s, 1)
                ON CONFLICT (company, role) DO UPDATE SET
                    latest_update_date = GREATEST(applications.latest_update_date, EXCLUDED.first_contact_date),
                    email_count = applications.email_count + 1,
                    current_status = CASE
                        WHEN EXCLUDED.current_status IN ('offered','interviewing') THEN EXCLUDED.current_status
                        WHEN applications.current_status = 'applied' THEN EXCLUDED.current_status
                        ELSE applications.current_status
                    END,
                    updated_at = NOW()
            """, (company, role, status, date, date))

    conn.commit()


def sync(days=None, dry_run=False):
    config = load_config()
    conn = get_connection(config)
    url = config["apps_script"]["url"]
    delay = config["apps_script"].get("request_delay", 2)

    print("=" * 50)
    print("  EMAIL SYNC")
    print("=" * 50)

    if days:
        since = datetime.now(timezone.utc) - timedelta(days=days)
        print(f"\nForced sync: last {days} days")
    else:
        last_date = get_last_email_date(conn)
        if last_date:
            since = last_date - timedelta(days=1)
            print(f"\nLast email in DB: {last_date.strftime('%Y-%m-%d %H:%M')}")
        else:
            since = datetime.now(timezone.utc) - timedelta(days=30)
            print("\nNo emails in DB, syncing last 30 days")

    query = f"after:{since.strftime('%Y/%m/%d')}"
    print(f"Gmail query: {query}")
    print()

    # Fetch
    print("Fetching emails...")
    emails = fetch_emails(url, query, delay=delay)
    print(f"  Total fetched: {len(emails)}")

    # Filter to new only
    existing_ids = get_existing_ids(conn)
    new_emails = [e for e in emails if e["id"] not in existing_ids]
    print(f"  Already in DB: {len(emails) - len(new_emails)}")
    print(f"  New to process: {len(new_emails)}")

    if not new_emails:
        print("\nNothing new to sync.")
        conn.close()
        return

    if dry_run:
        print("\n[DRY RUN] Would process these emails:")
        for e in new_emails[:20]:
            print(f"  {e.get('date', 'N/A')[:10]}  {e.get('from', '')[:40]}  {e.get('subject', '')[:50]}")
        if len(new_emails) > 20:
            print(f"  ... and {len(new_emails) - 20} more")
        conn.close()
        return

    # Classify and store
    print(f"\nClassifying and storing {len(new_emails)} emails...")
    stats = {"job": 0, "not_job": 0, "errors": 0}
    start_time = time.time()

    for i, email in enumerate(new_emails, 1):
        try:
            result = classify_email(email, config)
            store_email(conn, email, result)

            cat = result["category"]
            if cat == "not_job_related":
                stats["not_job"] += 1
            else:
                stats["job"] += 1

            subj = email.get("subject", "")[:45]
            company = result.get("company", "")
            if i % 10 == 0 or i == len(new_emails):
                elapsed = time.time() - start_time
                rate = i / elapsed if elapsed > 0 else 0
                print(f"  [{i}/{len(new_emails)}] ({rate:.1f}/s)  [{cat}] {subj}")

        except Exception as e:
            stats["errors"] += 1
            print(f"  [{i}/{len(new_emails)}] ERROR: {e}")

    elapsed = time.time() - start_time
    conn.close()

    print()
    print(f"Sync complete in {int(elapsed)}s")
    print(f"  Job-related:     {stats['job']}")
    print(f"  Not job-related: {stats['not_job']}")
    print(f"  Errors:          {stats['errors']}")


def main():
    parser = argparse.ArgumentParser(description="Sync emails since last DB update")
    parser.add_argument("--days", type=int, default=None,
                        help="Force sync last N days (ignores DB last date)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would be fetched without writing to DB")
    args = parser.parse_args()
    sync(days=args.days, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
