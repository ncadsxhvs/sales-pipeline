#!/usr/bin/env python3
"""Send personalized cold emails via Gmail SMTP.

Reads contacts.csv, checks unsubscribe list, sends emails using a
template with CAN-SPAM compliance. Supports dry-run and max-send limits.
"""

import argparse
import csv
import os
import smtplib
import sys
import time
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from dotenv import load_dotenv

load_dotenv()

GMAIL_USER = os.getenv("GMAIL_USER")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD")
SENDER_NAME = os.getenv("SENDER_NAME", "")
COMPANY_NAME = os.getenv("COMPANY_NAME", "")
PHYSICAL_ADDRESS = os.getenv("PHYSICAL_ADDRESS", "")
PHONE_NUMBER = os.getenv("PHONE_NUMBER", "")
EMAIL_ADDRESS = os.getenv("EMAIL_ADDRESS", "")

CAN_SPAM_FOOTER = """
---
This is a commercial email from {company_name}.
{physical_address}

Reply UNSUBSCRIBE to be removed from future emails.
""".strip()


def load_unsubscribe_list(path="unsubscribe_list.csv"):
    """Load unsubscribed emails into a set."""
    full_path = os.path.join(os.path.dirname(__file__) or ".", path)
    if not os.path.exists(full_path):
        return set()

    unsubscribed = set()
    with open(full_path, newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            if row:
                unsubscribed.add(row[0].strip().lower())
    return unsubscribed


def load_template(path="email_template.md"):
    """Load the email template file."""
    full_path = os.path.join(os.path.dirname(__file__) or ".", path)
    if not os.path.exists(full_path):
        print(f"ERROR: {full_path} not found. Create your email template first.")
        sys.exit(1)

    with open(full_path) as f:
        content = f.read()

    # Split on first blank line: first line is subject, rest is body
    lines = content.strip().split("\n")
    subject = lines[0].replace("Subject: ", "").strip()
    body = "\n".join(lines[1:]).strip()

    return subject, body


def send_email(to_email, subject, body, dry_run=False):
    """Send a single email via Gmail SMTP."""
    if dry_run:
        print(f"  [DRY RUN] To: {to_email}")
        print(f"  [DRY RUN] Subject: {subject}")
        print(f"  [DRY RUN] Body preview: {body[:100]}...")
        return True

    msg = MIMEMultipart()
    msg["From"] = f"{SENDER_NAME} <{GMAIL_USER}>" if SENDER_NAME else GMAIL_USER
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))

    for attempt in range(3):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=10) as server:
                server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
                server.send_message(msg)
            return True
        except smtplib.SMTPException as e:
            wait = 2 ** (attempt + 1)
            print(f"  RETRY: Send to {to_email} failed ({e}), waiting {wait}s...")
            time.sleep(wait)

    print(f"  ERROR: Could not send to {to_email} after 3 attempts")
    return False


def main():
    parser = argparse.ArgumentParser(description="Send cold emails from contacts.csv")
    parser.add_argument("--dry-run", action="store_true", help="Print emails without sending")
    parser.add_argument("--input", default="contacts.csv", help="Input CSV (default: contacts.csv)")
    parser.add_argument("--max-send", type=int, default=0, help="Max emails to send (0=all)")
    parser.add_argument("--delay", type=int, default=30, help="Seconds between emails (default: 30)")
    parser.add_argument("--test", type=str, default="", help="Send a test email to this address using sample data")
    args = parser.parse_args()

    if not args.dry_run:
        missing = []
        if not GMAIL_USER:
            missing.append("GMAIL_USER")
        if not GMAIL_APP_PASSWORD:
            missing.append("GMAIL_APP_PASSWORD")
        if not PHYSICAL_ADDRESS:
            missing.append("PHYSICAL_ADDRESS")
        if missing:
            print(f"ERROR: Set these in .env: {', '.join(missing)}")
            sys.exit(1)

    # --- Test mode: send one email to yourself with sample data ---
    if args.test:
        subject_template, body_template = load_template()
        replacements = {
            "company_name": "Sample Property Management Co.",
            "contact_name": "John",
            "sender_name": SENDER_NAME,
            "company_name_sender": COMPANY_NAME,
            "phone_number": PHONE_NUMBER,
            "email_address": EMAIL_ADDRESS,
        }
        footer = CAN_SPAM_FOOTER.format(
            company_name=COMPANY_NAME or "Our Company",
            physical_address=PHYSICAL_ADDRESS or "[ADDRESS REQUIRED]",
        )
        subject = subject_template.format(**replacements)
        body = body_template.format(**replacements)
        full_body = f"{body}\n\n{footer}"

        print(f"Sending TEST email to: {args.test}")
        print(f"Subject: {subject}")
        success = send_email(args.test, subject, full_body, dry_run=args.dry_run)
        if success:
            print("TEST email sent successfully! Check your inbox.")
        else:
            print("TEST email FAILED.")
        return

    input_path = os.path.join(os.path.dirname(__file__) or ".", args.input)

    if not os.path.exists(input_path):
        print(f"ERROR: {input_path} not found. Run find_businesses.py and enrich_emails.py first.")
        sys.exit(1)

    # Load template and unsubscribe list
    subject_template, body_template = load_template()
    unsubscribed = load_unsubscribe_list()
    if unsubscribed:
        print(f"Loaded {len(unsubscribed)} unsubscribed emails")

    footer = CAN_SPAM_FOOTER.format(
        company_name=COMPANY_NAME or "Our Company",
        physical_address=PHYSICAL_ADDRESS or "[ADDRESS REQUIRED]",
    )

    # Read contacts
    with open(input_path, newline="") as f:
        reader = csv.DictReader(f)
        contacts = list(reader)
        fieldnames = reader.fieldnames

    # Add sent_at if missing
    if "sent_at" not in fieldnames:
        fieldnames = list(fieldnames) + ["sent_at"]

    sent = 0
    skipped = 0
    failed = 0

    for contact in contacts:
        email = contact.get("email", "").strip()

        # Skip contacts without email
        if not email:
            continue

        # Skip already sent
        if contact.get("sent_at"):
            skipped += 1
            continue

        # Check unsubscribe list
        if email.lower() in unsubscribed:
            print(f"  SKIP (unsubscribed): {email}")
            skipped += 1
            continue

        # Check send limit
        if args.max_send and sent >= args.max_send:
            print(f"\nReached send limit ({args.max_send})")
            break

        # Personalize
        company = contact.get("business_name", "your company")
        contact_name = contact.get("contact_name", "")

        replacements = {
            "company_name": company,
            "contact_name": contact_name or "there",
            "sender_name": SENDER_NAME,
            "company_name_sender": COMPANY_NAME,
            "phone_number": PHONE_NUMBER,
            "email_address": EMAIL_ADDRESS,
        }

        subject = subject_template.format(**replacements)
        body = body_template.format(**replacements)
        full_body = f"{body}\n\n{footer}"

        print(f"Sending to: {email} ({company})")
        success = send_email(email, subject, full_body, dry_run=args.dry_run)

        if success:
            contact["sent_at"] = datetime.now().isoformat()
            sent += 1
        else:
            contact["sent_at"] = "failed"
            failed += 1

        # Delay between sends to avoid spam triggers
        if not args.dry_run and sent < len(contacts):
            print(f"  Waiting {args.delay}s before next send...")
            time.sleep(args.delay)

    # Write back with sent_at timestamps
    if not args.dry_run:
        with open(input_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(contacts)

    print(f"\nDone: {sent} sent, {skipped} skipped, {failed} failed")


if __name__ == "__main__":
    main()
