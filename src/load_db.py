#!/usr/bin/env python3
"""Phase 3: Load extracted and classified emails into PostgreSQL."""

import json
import sys
from pathlib import Path
from datetime import datetime
import psycopg2
from psycopg2.extras import execute_values
import yaml


def load_config():
    config_path = Path(__file__).parent / "config.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def get_connection(config):
    db = config["database"]
    return psycopg2.connect(
        host=db["host"],
        port=db["port"],
        dbname=db["name"],
        user=db["user"],
        password=db["password"],
    )


def init_schema(conn):
    schema_path = Path(__file__).parent / "schema.sql"
    with open(schema_path) as f:
        sql = f.read()
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()
    print("Database schema initialized")


def load_raw_emails(conn, emails):
    """Insert raw emails, skip duplicates."""
    sql = """
        INSERT INTO raw_emails (id, thread_id, subject, from_address, to_address,
            cc, date, snippet, is_unread, is_starred, labels, message_count)
        VALUES %s
        ON CONFLICT (id) DO NOTHING
    """
    rows = []
    for e in emails:
        date = None
        if e.get("date"):
            try:
                date = datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
            except ValueError:
                pass
        rows.append((
            e["id"], e.get("threadId", ""), e.get("subject", ""),
            e.get("from", ""), e.get("to", ""), e.get("cc", ""),
            date, e.get("snippet", ""),
            e.get("isUnread", False), e.get("isStarred", False),
            e.get("labels", []), e.get("messageCount", 1),
        ))

    with conn.cursor() as cur:
        execute_values(cur, sql, rows, page_size=200)
    conn.commit()
    print(f"  Loaded {len(rows)} raw emails into database")


def load_classifications(conn, classifications):
    """Insert classifications, skip duplicates."""
    sql = """
        INSERT INTO classified_emails (email_id, category, company, role,
            confidence, is_prefiltered)
        VALUES %s
        ON CONFLICT (email_id) DO UPDATE SET
            category = EXCLUDED.category,
            company = EXCLUDED.company,
            role = EXCLUDED.role,
            confidence = EXCLUDED.confidence,
            classified_at = NOW()
    """
    rows = []
    for c in classifications:
        rows.append((
            c["email_id"], c["category"], c.get("company", ""),
            c.get("role", ""), c.get("confidence", 0.5),
            c.get("is_prefiltered", False),
        ))

    with conn.cursor() as cur:
        execute_values(cur, sql, rows, page_size=200)
    conn.commit()
    print(f"  Loaded {len(rows)} classifications into database")


def build_applications(conn):
    """Aggregate classified emails into application records."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM application_emails")
        cur.execute("DELETE FROM applications")

        # Build applications from classified job emails
        cur.execute("""
            SELECT c.email_id, c.category, c.company, c.role, c.confidence,
                   r.date, r.subject, r.from_address
            FROM classified_emails c
            JOIN raw_emails r ON r.id = c.email_id
            WHERE c.category != 'not_job_related'
              AND c.company IS NOT NULL AND c.company != ''
            ORDER BY r.date ASC
        """)
        rows = cur.fetchall()

        app_map = {}  # (company_lower, role_lower) -> app data
        app_emails = []  # (company_key, email_id, category)

        for email_id, category, company, role, confidence, date, subject, from_addr in rows:
            company_clean = company.strip()
            role_clean = (role or "").strip()
            key = (company_clean.lower(), role_clean.lower())

            if key not in app_map:
                app_map[key] = {
                    "company": company_clean,
                    "role": role_clean,
                    "first_date": date,
                    "latest_date": date,
                    "statuses": [],
                    "email_count": 0,
                }

            app = app_map[key]
            if date:
                if not app["first_date"] or date < app["first_date"]:
                    app["first_date"] = date
                if not app["latest_date"] or date > app["latest_date"]:
                    app["latest_date"] = date
            app["statuses"].append(category)
            app["email_count"] += 1
            app_emails.append((key, email_id, category))

        STATUS_PRIORITY = {
            "offer": 6,
            "interview_invite": 5,
            "assessment": 4,
            "follow_up_hr": 3,
            "rejection": 2,
            "application_confirmation": 1,
            "outreach_sent": 0,
        }

        STATUS_MAP = {
            "offer": "offered",
            "interview_invite": "interviewing",
            "assessment": "interviewing",
            "follow_up_hr": "in_progress",
            "rejection": "rejected",
            "application_confirmation": "applied",
            "outreach_sent": "applied",
        }

        for key, app in app_map.items():
            best_status = max(app["statuses"], key=lambda s: STATUS_PRIORITY.get(s, -1))
            app["current_status"] = STATUS_MAP.get(best_status, "applied")

            cur.execute("""
                INSERT INTO applications (company, role, current_status,
                    first_contact_date, latest_update_date, email_count)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                app["company"], app["role"], app["current_status"],
                app["first_date"], app["latest_date"], app["email_count"],
            ))
            app["db_id"] = cur.fetchone()[0]

        for key, email_id, category in app_emails:
            if key in app_map:
                cur.execute("""
                    INSERT INTO application_emails (application_id, email_id, category)
                    VALUES (%s, %s, %s)
                    ON CONFLICT DO NOTHING
                """, (app_map[key]["db_id"], email_id, category))

    conn.commit()
    print(f"  Built {len(app_map)} application records")


def print_summary(conn):
    """Print KPI summary from the database."""
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM raw_emails")
        total_emails = cur.fetchone()[0]

        cur.execute("SELECT category, COUNT(*) FROM classified_emails GROUP BY category ORDER BY COUNT(*) DESC")
        categories = cur.fetchall()

        cur.execute("SELECT COUNT(*) FROM applications")
        total_apps = cur.fetchone()[0]

        cur.execute("SELECT current_status, COUNT(*) FROM applications GROUP BY current_status ORDER BY COUNT(*) DESC")
        statuses = cur.fetchall()

        cur.execute("""
            SELECT company, role, current_status, first_contact_date
            FROM applications ORDER BY first_contact_date DESC NULLS LAST LIMIT 10
        """)
        recent = cur.fetchall()

    print("\n" + "=" * 60)
    print("  EMAIL PIPELINE SUMMARY")
    print("=" * 60)
    print(f"\n  Total emails extracted:  {total_emails}")
    print(f"  Total applications:      {total_apps}")

    print("\n  Classifications:")
    for cat, count in categories:
        print(f"    {cat:<30s} {count:>5d}")

    print("\n  Application statuses:")
    for status, count in statuses:
        print(f"    {status:<20s} {count:>5d}")

    if recent:
        print("\n  Recent applications:")
        for company, role, status, date in recent:
            date_str = date.strftime("%Y-%m-%d") if date else "unknown"
            role_str = role[:30] if role else "N/A"
            print(f"    {date_str}  {company[:25]:<25s}  {role_str:<30s}  [{status}]")

    print("\n" + "=" * 60)


def load_all(config, raw_path=None, classified_path=None):
    data_dir = Path(__file__).parent / "data"
    raw_path = raw_path or data_dir / "raw_emails.json"
    classified_path = classified_path or data_dir / "classified_emails.json"

    conn = get_connection(config)
    try:
        init_schema(conn)

        print("Loading raw emails...")
        with open(raw_path) as f:
            raw = json.load(f)
        emails = raw.get("emails", raw) if isinstance(raw, dict) else raw
        load_raw_emails(conn, emails)

        print("Loading classifications...")
        with open(classified_path) as f:
            classified = json.load(f)
        classifications = classified.get("classifications", classified)
        load_classifications(conn, classifications)

        print("Building application records...")
        build_applications(conn)

        print_summary(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    cfg = load_config()
    load_all(cfg)
