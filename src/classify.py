#!/usr/bin/env python3
"""Phase 2: Pre-filter and classify emails using Ollama LLM."""

import json
import re
import time
import sys
from pathlib import Path
import requests
import yaml

CATEGORIES = [
    "rejection",
    "application_confirmation",
    "interview_invite",
    "follow_up_hr",
    "offer",
    "assessment",
    "outreach_sent",
    "not_job_related",
]

# Senders that are almost certainly NOT job-related
NOISE_SENDERS = [
    "linkedin.com", "jobalerts-noreply",
    "aliexpress", "amazon.com", "americanexpress",
    "consumersenergy", "replit.com",
    "gdg.community.dev", "noreply@gdg",
    "mailsuite.com", "daily-report@mailsuite",
    "mailer-daemon", "postmaster",
    "google.com/calendar", "calendar-notification",
    "noreply@github.com",
    "notifications@",
]

# Senders that are almost certainly job-related
JOB_SENDERS = [
    "@myworkday.com", "@lever.co", "@greenhouse",
    "@icims.com", "@talent.icims", "@workday.com",
    "@successfactors.com", "@taleo.", "@brassring.com",
    "@jobvite.com", "@smartrecruiters.com",
    "@hire.lever.co", "@jobs.", "careers@",
    "recruiting@", "talent@", "hr@", "hr-",
    "@applytojob.com", "@paylocity.com",
    "@workablemail.com", "@clrco.com",
    "@notifications.ukg.net",
]

# Subject patterns indicating job emails
JOB_SUBJECT_PATTERNS = [
    r"(?i)thank you for (your |)appl",
    r"(?i)application (received|status|confirmation|follow)",
    r"(?i)we(\'ve| have) received your (application|resume)",
    r"(?i)(not|no longer) (moving|move) forward",
    r"(?i)other candidates",
    r"(?i)not the best fit",
    r"(?i)no longer under consideration",
    r"(?i)interview (invite|invitation|schedule|request)",
    r"(?i)offer (letter|of employment)",
    r"(?i)pleased to (extend|offer|inform)",
    r"(?i)unfortunately",
    r"(?i)response to your application",
    r"(?i)your application (for|with|to)",
    r"(?i)job application",
    r"(?i)(submitted|received) your .*(application|resume)",
    r"(?i)reaching out for .* role",
    r"(?i)follow.up.*(application|interview|position)",
    r"(?i)(coding|technical) (challenge|assessment|test)",
]

CLASSIFICATION_PROMPT = """You are an email classifier for a job applicant's inbox. Classify this email into exactly one category.

Categories:
- rejection: Company rejected the application ("not moving forward", "other candidates", "not the best fit")
- application_confirmation: Confirmation that an application was received ("thank you for applying", "we've received your application")
- interview_invite: Invitation to interview or schedule a call
- follow_up_hr: HR/recruiter following up on an existing application
- offer: Job offer extended
- assessment: Request to complete a coding test, assessment, or questionnaire
- outreach_sent: Email SENT BY the applicant (Kshitij) to a recruiter or company
- not_job_related: Not related to job applications at all

Email:
Subject: {subject}
From: {from_addr}
To: {to_addr}
Date: {date}
Body: {snippet}

Respond with ONLY valid JSON, no other text:
{{"category": "one_of_the_categories_above", "company": "company name or empty string", "role": "job title/role or empty string", "confidence": 0.0_to_1.0}}"""


def load_config():
    config_path = Path(__file__).parent / "config.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


def prefilter(email):
    """Returns (is_job_related, category_or_none) based on heuristics."""
    from_addr = (email.get("from") or "").lower()
    subject = (email.get("subject") or "").lower()
    to_addr = (email.get("to") or "").lower()

    for pattern in NOISE_SENDERS:
        if pattern.lower() in from_addr:
            return False, "not_job_related"

    for pattern in JOB_SENDERS:
        if pattern.lower() in from_addr:
            return True, None

    for pattern in JOB_SUBJECT_PATTERNS:
        if re.search(pattern, subject) or re.search(pattern, email.get("snippet", "")):
            return True, None

    if "dkshitij@umich.edu" in from_addr:
        subj = email.get("subject", "")
        snippet = email.get("snippet", "").lower()
        if any(kw in snippet for kw in ["role", "position", "resume", "hiring", "recruiter"]):
            return True, "outreach_sent"

    return "uncertain", None


def classify_with_ollama(email, config):
    """Send email to Ollama for LLM classification."""
    prompt = CLASSIFICATION_PROMPT.format(
        subject=email.get("subject", ""),
        from_addr=email.get("from", ""),
        to_addr=email.get("to", ""),
        date=email.get("date", ""),
        snippet=email.get("snippet", "")[:config["classification"]["snippet_length"]],
    )

    url = f"{config['ollama']['base_url']}/api/chat"
    payload = {
        "model": config["ollama"]["model"],
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1, "num_predict": 200},
    }

    try:
        resp = requests.post(url, json=payload, timeout=config["ollama"]["timeout"])
        resp.raise_for_status()
        content = resp.json()["message"]["content"]
        result = json.loads(content)

        if result.get("category") not in CATEGORIES:
            result["category"] = "not_job_related"
        result.setdefault("company", "")
        result.setdefault("role", "")
        result.setdefault("confidence", 0.5)
        return result
    except (requests.RequestException, json.JSONDecodeError, KeyError) as e:
        print(f"    Classification error: {e}")
        return None


def classify_all(config, input_path=None, output_path=None):
    data_dir = Path(__file__).parent / "data"
    input_path = input_path or data_dir / "raw_emails.json"
    output_path = output_path or data_dir / "classified_emails.json"

    with open(input_path) as f:
        raw = json.load(f)
    emails = raw.get("emails", raw) if isinstance(raw, dict) else raw

    # Load existing classifications to support resuming
    existing = {}
    if output_path.exists():
        with open(output_path) as f:
            prev = json.load(f)
        for item in prev.get("classifications", []):
            existing[item["email_id"]] = item
        print(f"Loaded {len(existing)} existing classifications")

    classifications = list(existing.values())
    classified_ids = set(existing.keys())

    stats = {"prefiltered_noise": 0, "prefiltered_job": 0, "llm_classified": 0,
             "skipped_existing": 0, "errors": 0}

    print(f"Classifying {len(emails)} emails...")

    for i, email in enumerate(emails):
        eid = email["id"]
        if eid in classified_ids:
            stats["skipped_existing"] += 1
            continue

        is_job, preset_category = prefilter(email)

        if is_job is False:
            entry = {
                "email_id": eid,
                "category": preset_category,
                "company": "",
                "role": "",
                "confidence": 0.95,
                "is_prefiltered": True,
            }
            classifications.append(entry)
            classified_ids.add(eid)
            stats["prefiltered_noise"] += 1
            continue

        if preset_category == "outreach_sent":
            entry = {
                "email_id": eid,
                "category": "outreach_sent",
                "company": "",
                "role": "",
                "confidence": 0.8,
                "is_prefiltered": True,
            }
            classifications.append(entry)
            classified_ids.add(eid)
            stats["prefiltered_job"] += 1
            continue

        result = classify_with_ollama(email, config)
        if result:
            entry = {
                "email_id": eid,
                "category": result["category"],
                "company": result.get("company", ""),
                "role": result.get("role", ""),
                "confidence": result.get("confidence", 0.5),
                "is_prefiltered": False,
            }
            classifications.append(entry)
            classified_ids.add(eid)
            stats["llm_classified"] += 1
        else:
            stats["errors"] += 1

        done = stats["prefiltered_noise"] + stats["prefiltered_job"] + stats["llm_classified"] + stats["skipped_existing"]
        if done % 10 == 0:
            total = len(emails)
            pct = (done / total * 100) if total else 0
            print(f"  Progress: {done}/{total} ({pct:.0f}%) | "
                  f"LLM: {stats['llm_classified']} | "
                  f"Pre-filtered: {stats['prefiltered_noise'] + stats['prefiltered_job']}")

        if stats["llm_classified"] % config["classification"]["save_interval"] == 0 and stats["llm_classified"] > 0:
            save_classifications(output_path, classifications, stats)

    save_classifications(output_path, classifications, stats)

    print(f"\nClassification complete:")
    print(f"  Pre-filtered noise:  {stats['prefiltered_noise']}")
    print(f"  Pre-filtered job:    {stats['prefiltered_job']}")
    print(f"  LLM classified:      {stats['llm_classified']}")
    print(f"  Skipped (existing):  {stats['skipped_existing']}")
    print(f"  Errors:              {stats['errors']}")
    print(f"  Total:               {len(classifications)}")
    return classifications


def save_classifications(output_path, classifications, stats):
    data = {
        "classifications": classifications,
        "stats": stats,
        "classified_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(output_path, "w") as f:
        json.dump(data, f, indent=2)


if __name__ == "__main__":
    cfg = load_config()
    classify_all(cfg)
