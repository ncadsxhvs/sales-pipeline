#!/usr/bin/env python3
"""Find B2B businesses in New Jersey using Playwright headless browser.

Scrapes Google Maps search results for property managers, general contractors,
and commercial businesses in NJ. Then visits their websites to find contact
emails and procurement contacts.

No API keys required — uses headless Chrome to render pages like a real user.
"""

import argparse
import csv
import os
import re
import sys
import time
import random
from urllib.parse import urlparse, urljoin

from playwright.sync_api import sync_playwright

# Search queries for Google Maps
SEARCHES = [
    "property management companies in New Jersey",
    "general contractors in New Jersey",
    "commercial real estate management New Jersey",
    "facilities management companies New Jersey",
    "building maintenance companies New Jersey",
]

CSV_FIELDS = [
    "business_name",
    "address",
    "phone",
    "website",
    "email",
    "contact_name",
    "contact_title",
    "source",
    "category",
    "status",
]

EMAIL_PATTERN = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}"
)

JUNK_EMAIL_KEYWORDS = {
    "noreply", "no-reply", "example.com", "test@", "sentry",
    "wixpress", "googleapis", "schema.org", "facebook.com",
    "google.com", "yelp.com", "twitter.com", "instagram.com",
    "linkedin.com", ".gov", ".png", ".jpg", ".gif", ".svg",
    "support@", "abuse@", "privacy@", "legal@",
}


def is_junk_email(email):
    email_lower = email.lower()
    for kw in JUNK_EMAIL_KEYWORDS:
        if kw in email_lower:
            return True
    return False


def extract_domain(url):
    if not url:
        return ""
    try:
        if not url.startswith("http"):
            url = f"https://{url}"
        return urlparse(url).netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def scrape_google_maps(page, query, max_scroll=5):
    """Scrape Google Maps search results using Playwright."""
    results = []
    url = f"https://www.google.com/maps/search/{query.replace(' ', '+')}"

    print(f"  Loading: {query}")
    try:
        page.goto(url, wait_until="networkidle", timeout=30000)
    except Exception as e:
        print(f"  WARN: Page load timeout for '{query}': {e}")
        try:
            page.wait_for_timeout(5000)
        except Exception:
            return results

    # Accept cookies if prompted
    try:
        accept_btn = page.locator("button:has-text('Accept all')")
        if accept_btn.count() > 0:
            accept_btn.first.click()
            page.wait_for_timeout(2000)
    except Exception:
        pass

    # Scroll the results panel to load more
    results_panel = page.locator("div[role='feed']")
    if results_panel.count() == 0:
        results_panel = page.locator("div[role='main']")

    for scroll in range(max_scroll):
        try:
            results_panel.first.evaluate("el => el.scrollTop = el.scrollHeight")
            page.wait_for_timeout(random.randint(1500, 3000))
        except Exception:
            break

    # Extract business listings
    listings = page.locator("a[href*='/maps/place/']")
    count = listings.count()
    print(f"  Found {count} listings")

    seen_names = set()
    for i in range(count):
        try:
            listing = listings.nth(i)
            aria_label = listing.get_attribute("aria-label") or ""
            href = listing.get_attribute("href") or ""

            if not aria_label or aria_label in seen_names:
                continue
            seen_names.add(aria_label)

            results.append({
                "business_name": aria_label,
                "maps_url": href,
                "source": "google_maps",
                "category": query.split(" in ")[0] if " in " in query else query,
            })
        except Exception:
            continue

    return results


def get_place_details(page, maps_url):
    """Visit a Google Maps place page to get phone, website, address."""
    details = {"phone": "", "website": "", "address": ""}

    try:
        page.goto(maps_url, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(random.randint(2000, 4000))
    except Exception:
        return details

    # Website
    try:
        website_link = page.locator("a[data-item-id='authority']")
        if website_link.count() > 0:
            details["website"] = website_link.first.get_attribute("href") or ""
    except Exception:
        pass

    # Phone
    try:
        phone_btn = page.locator("button[data-item-id*='phone']")
        if phone_btn.count() > 0:
            phone_text = phone_btn.first.get_attribute("aria-label") or ""
            # Extract phone number from aria-label like "Phone: (555) 123-4567"
            phone_match = re.search(r"[\(\d][\d\s\(\)\-\.]+\d", phone_text)
            if phone_match:
                details["phone"] = phone_match.group()
    except Exception:
        pass

    # Address
    try:
        addr_btn = page.locator("button[data-item-id='address']")
        if addr_btn.count() > 0:
            details["address"] = addr_btn.first.get_attribute("aria-label") or ""
            details["address"] = details["address"].replace("Address: ", "")
    except Exception:
        pass

    return details


def scrape_website_for_contacts(page, website_url):
    """Visit a business website to find emails and contact info."""
    if not website_url:
        return [], []

    if not website_url.startswith("http"):
        website_url = f"https://{website_url}"

    domain = extract_domain(website_url)
    emails_found = set()
    contacts_found = []

    pages_to_try = [
        website_url,
        urljoin(website_url, "/contact"),
        urljoin(website_url, "/contact-us"),
        urljoin(website_url, "/about"),
        urljoin(website_url, "/about-us"),
    ]

    for page_url in pages_to_try:
        try:
            page.goto(page_url, wait_until="domcontentloaded", timeout=15000)
            page.wait_for_timeout(random.randint(1000, 2000))
        except Exception:
            continue

        try:
            text = page.content()
        except Exception:
            continue

        # Find emails
        for email in EMAIL_PATTERN.findall(text):
            if not is_junk_email(email):
                email_domain = email.split("@")[1].lower()
                if domain and (email_domain in domain or domain in email_domain):
                    emails_found.add(email)
                elif not emails_found:
                    emails_found.add(email)

        # Look for procurement/decision-maker titles
        target_titles = [
            "procurement", "facilities", "operations", "owner",
            "president", "manager", "director", "purchasing",
            "principal", "partner",
        ]
        pattern = "|".join(target_titles)

        try:
            elements = page.locator(f"text=/{pattern}/i").all()
            for el in elements[:5]:
                try:
                    context = el.text_content()
                    if context and len(context.strip()) > 10:
                        contacts_found.append(context.strip()[:200])
                except Exception:
                    pass
        except Exception:
            pass

        if emails_found:
            break

    return list(emails_found), contacts_found


def deduplicate(contacts):
    seen_domains = set()
    seen_names = set()
    unique = []

    for c in contacts:
        domain = extract_domain(c.get("website", ""))
        name_key = c["business_name"].lower().strip()

        if domain and domain in seen_domains:
            continue
        if name_key in seen_names:
            continue

        if domain:
            seen_domains.add(domain)
        seen_names.add(name_key)
        unique.append(c)

    return unique


def main():
    parser = argparse.ArgumentParser(description="Find B2B businesses in NJ via Google Maps scraping")
    parser.add_argument("--dry-run", action="store_true", help="Print plan without scraping")
    parser.add_argument("--output", default="contacts.csv", help="Output CSV (default: contacts.csv)")
    parser.add_argument("--target", type=int, default=50, help="Target number of businesses (default: 50)")
    parser.add_argument("--skip-enrich", action="store_true", help="Skip website scraping for emails")
    parser.add_argument("--headless", action="store_true", default=True, help="Run browser in headless mode (default)")
    parser.add_argument("--no-headless", action="store_false", dest="headless", help="Show browser window")
    args = parser.parse_args()

    if args.dry_run:
        print("[DRY RUN] Would scrape Google Maps for:")
        for q in SEARCHES:
            print(f"  - {q}")
        print(f"\nWould then visit each business's Google Maps page for details.")
        print(f"Would then visit each business website for contact emails.")
        print(f"Target: {args.target} businesses → {args.output}")
        return

    all_contacts = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=args.headless)
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()

        # Step 1: Scrape Google Maps
        print("=" * 60)
        print("STEP 1: Scraping Google Maps")
        print("=" * 60)

        for query in SEARCHES:
            if len(all_contacts) >= args.target * 2:
                break
            results = scrape_google_maps(page, query)
            print(f"    → {len(results)} businesses found")
            all_contacts.extend(results)

        # Deduplicate
        before = len(all_contacts)
        all_contacts = deduplicate(all_contacts)
        print(f"\nDeduplication: {before} → {len(all_contacts)} unique")

        # Trim to target
        all_contacts = all_contacts[: args.target]
        print(f"Selected {len(all_contacts)} businesses")

        # Step 2: Get details from Google Maps pages
        print("\n" + "=" * 60)
        print("STEP 2: Getting business details from Google Maps")
        print("=" * 60)

        for i, contact in enumerate(all_contacts):
            maps_url = contact.pop("maps_url", "")
            if not maps_url:
                continue

            print(f"  [{i+1}/{len(all_contacts)}] {contact['business_name']}")
            details = get_place_details(page, maps_url)
            contact.update(details)

        # Step 3: Scrape websites for contact emails
        if not args.skip_enrich:
            print("\n" + "=" * 60)
            print("STEP 3: Scraping websites for contact emails")
            print("=" * 60)

            for i, contact in enumerate(all_contacts):
                website = contact.get("website", "")
                if not website:
                    contact.setdefault("email", "")
                    contact.setdefault("contact_name", "")
                    contact.setdefault("contact_title", "")
                    contact["status"] = "no_website"
                    continue

                print(f"  [{i+1}/{len(all_contacts)}] {contact['business_name']}: {website}")
                emails, contacts_info = scrape_website_for_contacts(page, website)

                contact["email"] = emails[0] if emails else ""
                contact["status"] = "enriched" if emails else "no_email_found"
                contact["contact_name"] = contacts_info[0][:100] if contacts_info else ""
                contact["contact_title"] = ""
        else:
            for c in all_contacts:
                c.setdefault("email", "")
                c.setdefault("contact_name", "")
                c.setdefault("contact_title", "")
                c.setdefault("status", "new")

        browser.close()

    # Ensure all fields present
    for c in all_contacts:
        for field in CSV_FIELDS:
            c.setdefault(field, "")

    # Write CSV
    output_path = os.path.join(os.path.dirname(__file__) or ".", args.output)
    with open(output_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(all_contacts)

    with_email = sum(1 for c in all_contacts if c.get("email"))
    with_phone = sum(1 for c in all_contacts if c.get("phone"))
    with_website = sum(1 for c in all_contacts if c.get("website"))

    print(f"\n{'=' * 60}")
    print(f"DONE: {len(all_contacts)} businesses → {args.output}")
    print(f"  With phone:   {with_phone}")
    print(f"  With website: {with_website}")
    print(f"  With email:   {with_email}")
    print(f"\nNEXT: Review {args.output}, remove off-target businesses, then run send_emails.py")


if __name__ == "__main__":
    main()
