#!/usr/bin/env python3
"""Main pipeline orchestrator. Run all phases or individual steps."""

import argparse
import sys
import time
from pathlib import Path
import yaml

from extract import extract_all, load_config
from classify import classify_all
from load_db import load_all


def run_pipeline(phases=None):
    config = load_config()
    data_dir = Path(__file__).parent / "data"
    phases = phases or ["extract", "classify", "load"]

    start = time.time()
    print("=" * 60)
    print("  EMAIL PIPELINE")
    print("=" * 60)

    if "extract" in phases:
        print("\n--- Phase 1: Extract Emails ---")
        extract_all(config)

    if "classify" in phases:
        raw_path = data_dir / "raw_emails.json"
        if not raw_path.exists():
            print("ERROR: No raw_emails.json found. Run extraction first.")
            sys.exit(1)
        print("\n--- Phase 2: Classify Emails ---")
        classify_all(config)

    if "load" in phases:
        raw_path = data_dir / "raw_emails.json"
        classified_path = data_dir / "classified_emails.json"
        if not raw_path.exists() or not classified_path.exists():
            print("ERROR: Missing data files. Run extraction and classification first.")
            sys.exit(1)
        print("\n--- Phase 3: Load into Database ---")
        load_all(config)

    elapsed = time.time() - start
    minutes = int(elapsed // 60)
    seconds = int(elapsed % 60)
    print(f"\nPipeline finished in {minutes}m {seconds}s")


def main():
    parser = argparse.ArgumentParser(description="Email classification pipeline")
    parser.add_argument(
        "phase",
        nargs="?",
        choices=["extract", "classify", "load", "all"],
        default="all",
        help="Which phase to run (default: all)",
    )
    args = parser.parse_args()

    if args.phase == "all":
        run_pipeline()
    else:
        run_pipeline(phases=[args.phase])


if __name__ == "__main__":
    main()
