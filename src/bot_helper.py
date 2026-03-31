#!/usr/bin/env python3
"""Helper script for OpenClaw bot to interact with the email pipeline.

Usage:
  python3 bot_helper.py summary          - Show KPI summary
  python3 bot_helper.py recent [N]       - Show N most recent applications (default 10)
  python3 bot_helper.py status rejected  - List applications by status
  python3 bot_helper.py search <term>    - Search applications by company/role
  python3 bot_helper.py check_new        - Fetch and classify new emails since last run
  python3 bot_helper.py kpi              - Detailed KPI breakdown
  python3 bot_helper.py monthly          - Per-month breakdown (applied, rejected, ghosted, responded)
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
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


def cmd_summary(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM raw_emails")
        total_emails = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM applications")
        total_apps = cur.fetchone()[0]

        cur.execute("""
            SELECT current_status, COUNT(*)
            FROM applications GROUP BY current_status ORDER BY COUNT(*) DESC
        """)
        statuses = cur.fetchall()

        cur.execute("""
            SELECT category, COUNT(*)
            FROM classified_emails
            WHERE category != 'not_job_related'
            GROUP BY category ORDER BY COUNT(*) DESC
        """)
        categories = cur.fetchall()

        cur.execute("""
            SELECT COUNT(*) FROM applications WHERE current_status = 'rejected'
        """)
        rejected = cur.fetchone()[0]

        cur.execute("""
            SELECT COUNT(*) FROM applications
            WHERE current_status IN ('interviewing', 'offered', 'in_progress')
        """)
        active = cur.fetchone()[0]

        response_rate = 0
        if total_apps > 0:
            cur.execute("""
                SELECT COUNT(*) FROM applications
                WHERE current_status != 'applied'
            """)
            responded = cur.fetchone()[0]
            response_rate = round(responded / total_apps * 100, 1)

    print(f"=== Job Application Tracker ===")
    print(f"Total emails tracked: {total_emails}")
    print(f"Total applications: {total_apps}")
    print(f"Response rate: {response_rate}%")
    print(f"Active (interviewing/offered): {active}")
    print(f"Rejected: {rejected}")
    print()
    print("Status breakdown:")
    for status, count in statuses:
        print(f"  {status}: {count}")
    print()
    print("Email categories (job-related):")
    for cat, count in categories:
        print(f"  {cat}: {count}")


def cmd_recent(conn, limit=10):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT company, role, current_status, latest_update_date, email_count
            FROM applications
            ORDER BY latest_update_date DESC NULLS LAST
            LIMIT %s
        """, (limit,))
        rows = cur.fetchall()

    print(f"=== {limit} Most Recent Applications ===")
    for company, role, status, date, email_count in rows:
        date_str = date.strftime("%Y-%m-%d") if date else "N/A"
        role_str = (role or "N/A")[:40]
        print(f"  {date_str}  {company[:30]:<30s}  {role_str:<40s}  [{status}] ({email_count} emails)")


def cmd_status(conn, status):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT company, role, first_contact_date, latest_update_date
            FROM applications
            WHERE current_status = %s
            ORDER BY latest_update_date DESC NULLS LAST
        """, (status,))
        rows = cur.fetchall()

    print(f"=== Applications with status: {status} ({len(rows)} total) ===")
    for company, role, first_date, latest_date in rows:
        first = first_date.strftime("%Y-%m-%d") if first_date else "N/A"
        latest = latest_date.strftime("%Y-%m-%d") if latest_date else "N/A"
        role_str = (role or "N/A")[:40]
        print(f"  {company[:30]:<30s}  {role_str:<40s}  applied: {first}  last update: {latest}")


def cmd_search(conn, term):
    with conn.cursor() as cur:
        cur.execute("""
            SELECT company, role, current_status, first_contact_date, latest_update_date
            FROM applications
            WHERE LOWER(company) LIKE %s OR LOWER(role) LIKE %s
            ORDER BY latest_update_date DESC NULLS LAST
        """, (f"%{term.lower()}%", f"%{term.lower()}%"))
        rows = cur.fetchall()

    print(f"=== Search results for '{term}' ({len(rows)} matches) ===")
    for company, role, status, first_date, latest_date in rows:
        date_str = latest_date.strftime("%Y-%m-%d") if latest_date else "N/A"
        role_str = (role or "N/A")[:40]
        print(f"  {company[:30]:<30s}  {role_str:<40s}  [{status}]  {date_str}")


def cmd_kpi(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM applications")
        total = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status = 'rejected'")
        rejected = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status = 'applied'")
        applied_only = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status = 'interviewing'")
        interviewing = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status = 'offered'")
        offered = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status = 'in_progress'")
        in_progress = cur.fetchone()[0]

        cur.execute("""
            SELECT AVG(EXTRACT(EPOCH FROM (latest_update_date - first_contact_date)) / 86400)
            FROM applications
            WHERE current_status = 'rejected'
              AND first_contact_date IS NOT NULL
              AND latest_update_date IS NOT NULL
              AND latest_update_date > first_contact_date
        """)
        avg_rejection_days = cur.fetchone()[0]

        cur.execute("""
            SELECT DATE_TRUNC('month', first_contact_date) AS month, COUNT(*)
            FROM applications
            WHERE first_contact_date IS NOT NULL
            GROUP BY month ORDER BY month DESC LIMIT 6
        """)
        monthly = cur.fetchall()

        cur.execute("""
            SELECT company, COUNT(*) as cnt
            FROM applications GROUP BY company
            HAVING COUNT(*) > 1
            ORDER BY cnt DESC LIMIT 10
        """)
        top_companies = cur.fetchall()

    ghosted = applied_only
    responded = total - applied_only if total > 0 else 0
    response_rate = round(responded / total * 100, 1) if total > 0 else 0
    rejection_rate = round(rejected / total * 100, 1) if total > 0 else 0

    print("=== Job Application KPIs ===")
    print()
    print("Funnel:")
    print(f"  Total applications:  {total}")
    print(f"  Got response:        {responded} ({response_rate}%)")
    print(f"  Rejected:            {rejected} ({rejection_rate}%)")
    print(f"  Interviewing:        {interviewing}")
    print(f"  Offered:             {offered}")
    print(f"  In progress:         {in_progress}")
    print(f"  Ghosted (no reply):  {ghosted}")
    print()
    if avg_rejection_days is not None:
        print(f"  Avg days to rejection: {avg_rejection_days:.1f}")
    print()
    if monthly:
        print("Applications by month:")
        for month, count in monthly:
            print(f"  {month.strftime('%Y-%m')}: {count}")
    print()
    if top_companies:
        print("Companies with multiple applications:")
        for company, count in top_companies:
            print(f"  {company}: {count} roles")


def classify_email_with_ollama(email, config):
    """Classify a single email using Ollama."""
    from classify import classify_with_ollama, prefilter, CATEGORIES
    is_job, preset = prefilter(email)
    if is_job is False:
        return {"category": "not_job_related", "company": "", "role": "", "confidence": 0.95}
    if preset == "outreach_sent":
        return {"category": "outreach_sent", "company": "", "role": "", "confidence": 0.8}
    result = classify_with_ollama(email, config)
    return result or {"category": "not_job_related", "company": "", "role": "", "confidence": 0.3}


def cmd_monthly(conn):
    """Per-month breakdown: applied, rejected, ghosted, responded, interviewing, offered."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT
                DATE_TRUNC('month', first_contact_date) AS month,
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE current_status = 'rejected') AS rejected,
                COUNT(*) FILTER (WHERE current_status = 'applied') AS ghosted,
                COUNT(*) FILTER (WHERE current_status NOT IN ('applied', 'rejected')) AS responded,
                COUNT(*) FILTER (WHERE current_status = 'interviewing') AS interviewing,
                COUNT(*) FILTER (WHERE current_status = 'offered') AS offered,
                COUNT(*) FILTER (WHERE current_status = 'in_progress') AS in_progress
            FROM applications
            WHERE first_contact_date IS NOT NULL
            GROUP BY month
            ORDER BY month DESC
            LIMIT 12
        """)
        rows = cur.fetchall()

    print("=== Monthly Job Application Breakdown ===")
    print()
    print(f"  {'Month':<10s}  {'Applied':>7s}  {'Rejected':>8s}  {'Ghosted':>7s}  {'Responded':>9s}  {'Interviewing':>12s}  {'Offered':>7s}  {'In Progress':>11s}")
    print(f"  {'-----':<10s}  {'-------':>7s}  {'--------':>8s}  {'-------':>7s}  {'---------':>9s}  {'------------':>12s}  {'-------':>7s}  {'-----------':>11s}")
    for month, total, rejected, ghosted, responded, interviewing, offered, in_progress in rows:
        m = month.strftime('%Y-%m')
        print(f"  {m:<10s}  {total:>7d}  {rejected:>8d}  {ghosted:>7d}  {responded:>9d}  {interviewing:>12d}  {offered:>7d}  {in_progress:>11d}")

    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM applications")
        grand_total = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status = 'rejected'")
        grand_rejected = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status = 'applied'")
        grand_ghosted = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM applications WHERE current_status NOT IN ('applied', 'rejected')")
        grand_responded = cur.fetchone()[0]

    print()
    print(f"  All-time totals: {grand_total} applied, {grand_rejected} rejected, {grand_ghosted} ghosted, {grand_responded} responded")


def cmd_check_new(config, conn):
    """Fetch recent emails and classify any new ones not in the DB."""
    url = config["apps_script"]["url"]

    with conn.cursor() as cur:
        cur.execute("SELECT id FROM raw_emails")
        existing_ids = {row[0] for row in cur.fetchall()}

    print("Fetching recent emails...")
    all_emails = []
    start = 0
    while True:
        resp = requests.get(url, params={"count": 50, "q": "newer_than:2d", "start": start, "full": "true"}, timeout=60)
        resp.raise_for_status()
        data = resp.json()
        batch = data.get("emails", [])
        all_emails.extend(batch)
        if not data.get("hasMore", False) or len(batch) == 0:
            break
        start += 50
    emails = all_emails
    print(f"  Found {len(emails)} emails from the last 2 days")

    new_emails = [e for e in emails if e["id"] not in existing_ids]
    if not new_emails:
        print("  No new emails to process")
        return

    print(f"  {len(new_emails)} new emails to classify")

    from datetime import datetime
    for email in new_emails:
        result = classify_email_with_ollama(email, config)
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
                email["id"], result["category"], result.get("company", ""),
                result.get("role", ""), result.get("confidence", 0.5),
                result.get("is_prefiltered", False),
            ))

        category = result["category"]
        company = result.get("company", "")
        if category not in ("not_job_related",) and company:
            role = result.get("role", "")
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
                """, (company, role, _category_to_status(category), date, date))

        conn.commit()
        subj = email.get("subject", "")[:50]
        print(f"    [{category}] {subj}")

    print(f"\nProcessed {len(new_emails)} new emails")


def _category_to_status(category):
    return {
        "offer": "offered",
        "interview_invite": "interviewing",
        "assessment": "interviewing",
        "follow_up_hr": "in_progress",
        "rejection": "rejected",
        "application_confirmation": "applied",
        "outreach_sent": "applied",
    }.get(category, "applied")


def main():
    parser = argparse.ArgumentParser(description="Email pipeline bot helper")
    parser.add_argument("command", choices=["summary", "recent", "status", "search", "kpi", "monthly", "check_new"])
    parser.add_argument("args", nargs="*", default=[])
    args = parser.parse_args()

    config = load_config()
    conn = get_connection(config)

    try:
        if args.command == "summary":
            cmd_summary(conn)
        elif args.command == "recent":
            limit = int(args.args[0]) if args.args else 10
            cmd_recent(conn, limit)
        elif args.command == "status":
            if not args.args:
                print("Usage: bot_helper.py status <applied|rejected|interviewing|offered|in_progress>")
                sys.exit(1)
            cmd_status(conn, args.args[0])
        elif args.command == "search":
            if not args.args:
                print("Usage: bot_helper.py search <term>")
                sys.exit(1)
            cmd_search(conn, " ".join(args.args))
        elif args.command == "kpi":
            cmd_kpi(conn)
        elif args.command == "monthly":
            cmd_monthly(conn)
        elif args.command == "check_new":
            cmd_check_new(config, conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
