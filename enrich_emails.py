#!/usr/bin/env python3
"""Enrich contacts.csv with email addresses using Hunter.io API.

Reads contacts.csv, looks up emails by domain, writes back with
email and enrichment_status columns.
"""

import argparse
import csv
import os
import sys
import time
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

load_dotenv()

HUNTER_API_KEY = os.getenv("HUNTER_API_KEY")
HUNTER_URL = "https://api.hunter.io/v2/domain-search"


def extract_domain(url):
    """Extract domain from a URL."""
    if not url:
        return ""
    try:
        parsed = urlparse(url if url.startswith("http") else f"https://{url}")
        domain = parsed.netloc or parsed.path
        domain = domain.lower().removeprefix("www.")
        return domain
    except Exception:
        return ""


def lookup_email(domain, dry_run=False):
    """Look up email for a domain via Hunter.io. Returns (email, status)."""
    if dry_run:
        print(f"  [DRY RUN] Would look up: {domain}")
        return "", "dry_run"

    params = {"domain": domain, "api_key": HUNTER_API_KEY}

    for attempt in range(3):
        try:
            resp = requests.get(HUNTER_URL, params=params, timeout=10)

            if resp.status_code == 429:
                wait = 2 ** (attempt + 1)
                print(f"  RATE LIMITED on {domain}, waiting {wait}s...")
                time.sleep(wait)
                continue

            resp.raise_for_status()
            data = resp.json().get("data", {})
            emails = data.get("emails", [])

            if emails:
                # Prefer the first email with highest confidence
                best = max(emails, key=lambda e: e.get("confidence", 0))
                return best.get("value", ""), "found"
            else:
                return "", "no_email_found"

        except requests.RequestException as e:
            wait = 2 ** (attempt + 1)
            print(f"  RETRY: {domain} failed ({e}), waiting {wait}s...")
            time.sleep(wait)

    print(f"  ERROR: Could not enrich {domain} after 3 attempts")
    return "", "error"


def main():
    parser = argparse.ArgumentParser(description="Enrich contacts with email addresses")
    parser.add_argument("--dry-run", action="store_true", help="Print actions without calling APIs")
    parser.add_argument("--input", default="contacts.csv", help="Input CSV (default: contacts.csv)")
    parser.add_argument("--limit", type=int, default=0, help="Max lookups (0=unlimited, use to preserve quota)")
    args = parser.parse_args()

    if not args.dry_run and not HUNTER_API_KEY:
        print("ERROR: Set HUNTER_API_KEY in .env or environment")
        sys.exit(1)

    input_path = os.path.join(os.path.dirname(__file__) or ".", args.input)

    if not os.path.exists(input_path):
        print(f"ERROR: {input_path} not found. Run find_businesses.py first.")
        sys.exit(1)

    # Read existing contacts
    with open(input_path, newline="") as f:
        reader = csv.DictReader(f)
        contacts = list(reader)

    if not contacts:
        print("No contacts found in CSV.")
        return

    # Add email columns if missing
    enriched_fields = list(contacts[0].keys())
    if "email" not in enriched_fields:
        enriched_fields.extend(["email", "enrichment_status"])

    lookups = 0
    found = 0
    skipped = 0

    for contact in contacts:
        # Skip already enriched contacts
        if contact.get("enrichment_status") in ("found", "no_email_found", "no_website"):
            skipped += 1
            continue

        domain = extract_domain(contact.get("website", ""))

        if not domain:
            contact["email"] = ""
            contact["enrichment_status"] = "no_website"
            skipped += 1
            print(f"  SKIP (no website): {contact['business_name']}")
            continue

        if args.limit and lookups >= args.limit:
            print(f"\nReached lookup limit ({args.limit}). Remaining contacts unenriched.")
            break

        print(f"  Looking up: {contact['business_name']} ({domain})")
        email, status = lookup_email(domain, dry_run=args.dry_run)
        contact["email"] = email
        contact["enrichment_status"] = status
        lookups += 1

        if email:
            found += 1
            print(f"    Found: {email}")

        time.sleep(1)  # be gentle with the API

    # Write back
    if not args.dry_run:
        with open(input_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=enriched_fields)
            writer.writeheader()
            writer.writerows(contacts)

    print(f"\nDone: {lookups} lookups, {found} emails found, {skipped} skipped")
    print(f"Hunter.io free tier: {50 - lookups}/50 lookups remaining this month")
    print("NEXT: Review contacts.csv, then run send_emails.py")


if __name__ == "__main__":
    main()
