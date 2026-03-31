#!/usr/bin/env python3
"""Phase 1: Extract all emails from Gmail via Apps Script endpoint."""

import json
import time
import sys
from pathlib import Path
import requests
import yaml


def load_config():
    config_path = Path(__file__).parent / "config.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def fetch_batch(url, start, count, full=True):
    params = {"start": start, "count": count, "q": ""}
    if full:
        params["full"] = "true"
    resp = requests.get(url, params=params, timeout=60)
    resp.raise_for_status()
    return resp.json()


def extract_all(config, output_path=None):
    url = config["apps_script"]["url"]
    batch_size = config["apps_script"]["batch_size"]
    delay = config["apps_script"]["request_delay"]
    data_dir = Path(__file__).parent / "data"
    data_dir.mkdir(exist_ok=True)
    output_path = output_path or data_dir / "raw_emails.json"

    all_emails = []
    start = 0
    batch_num = 0

    # Resume from existing file if present
    if output_path.exists():
        with open(output_path) as f:
            existing = json.load(f)
        all_emails = existing.get("emails", [])
        seen_ids = {e["id"] for e in all_emails}
        start = len(all_emails)
        print(f"Resuming from {start} previously extracted emails")
    else:
        seen_ids = set()

    print(f"Extracting emails from Apps Script (batch size: {batch_size})...")

    while True:
        batch_num += 1
        try:
            result = fetch_batch(url, start, batch_size)
        except requests.RequestException as e:
            print(f"  Request failed at start={start}: {e}")
            print("  Saving progress and retrying in 10s...")
            save_progress(output_path, all_emails)
            time.sleep(10)
            continue

        batch_emails = result.get("emails", [])
        new_count = 0
        for email in batch_emails:
            if email["id"] not in seen_ids:
                all_emails.append(email)
                seen_ids.add(email["id"])
                new_count += 1

        total = len(all_emails)
        print(f"  Batch {batch_num}: fetched {len(batch_emails)}, "
              f"new {new_count}, total {total}")

        if batch_num % 10 == 0:
            save_progress(output_path, all_emails)

        has_more = result.get("hasMore", False)
        if not has_more or len(batch_emails) == 0:
            break

        start += batch_size
        time.sleep(delay)

    save_progress(output_path, all_emails)
    print(f"\nExtraction complete: {len(all_emails)} emails saved to {output_path}")
    return all_emails


def save_progress(output_path, emails):
    data = {
        "emails": emails,
        "count": len(emails),
        "extracted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(output_path, "w") as f:
        json.dump(data, f, indent=2)


if __name__ == "__main__":
    cfg = load_config()
    extract_all(cfg)
