import html
import json
import os
import re
import smtplib
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests

# --- CONFIGURATION ---
SEEN_FILE = "seen_jobs.json"
TIMEOUT = 15
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JobAlertBot/1.0)"}

# Verified direct ATS boards (polled straight from the company's API)
GREENHOUSE_BOARDS = {
    "Stripe": "stripe",
    "Reddit": "reddit",
    "Instacart": "instacart",
    "DoorDash": "doordashusa",
    "Okta": "okta",
    "MongoDB": "mongodb",
    "Dropbox": "dropbox",
    "PagerDuty": "pagerduty",
    "StackAdapt": "stackadapt",
    "Pinterest": "pinterest",
    "HubSpot": "hubspotjobs",
    "Cloudflare": "cloudflare",
    "Datadog": "datadog",
    "Elastic": "elastic",
}

ASHBY_BOARDS = {
    "Wealthsimple": "wealthsimple",
    "1Password": "1password",
    "Cohere": "cohere",
}

LEVER_BOARDS = {
    "Veeva Systems": "veeva",
}

# SimplifyJobs raw JSON feeds (includes SWE, Cloud, AI/ML, Product Management & Hardware)
SIMPLIFY_FEEDS = {
    "Internships 2027": "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    "New Grad": "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
}

# Microsoft direct Eightfold queries (Canada + U.S., all disciplines: SWE, Cloud, CSA, Solutions, PM/TPM, IT)
MICROSOFT_QUERIES = [
    ("intern", "Canada"),
    ("university", "Canada"),
    ("early career", "Canada"),
    ("intern", "United States"),
    ("university", "United States"),
    ("early career", "United States"),
]

MAG7_KEYWORDS = [
    "google", "alphabet", "amazon", "aws", "apple", "meta",
    "microsoft", "nvidia", "tesla",
]

CANADA_TECH_KEYWORDS = [
    "canada life", "sun life", "sunlife", "activision", "sledgehammer",
    "demonware", "next level games", "ebay", "linkedin", "github", "block",
    "square", "snowflake", "autodesk", "electronic arts", "ea", "spotify",
    "cloudflare", "datadog", "elastic", "cohere", "samsung", "amd",
    "advanced micro devices", "qualcomm", "intel", "cisco", "ibm", "intuit",
    "salesforce", "dayforce", "ceridian", "servicenow", "workday", "pinterest",
    "wayfair", "uber", "dropbox", "okta", "pagerduty", "veeva", "hubspot",
    "atlassian", "stripe", "instacart", "doordash", "reddit", "shopify",
    "wealthsimple", "mongodb", "cockroach", "kinaxis", "fullscript", "assent",
    "snyk", "cohesity", "blackberry", "qnx", "broadcom", "microchip", "dell",
    "ross video", "hp inc", "hewlett packard", "hpe", "asus", "lenovo",
    "acer", "msi", "lg electronics", "sony", "panasonic", "canon", "logitech",
    "corsair", "1password", "clio", "ada", "stackadapt", "american express",
    "amex", "visa", "mastercard",
]

MAG7_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in MAG7_KEYWORDS) + r")\b", re.I
)
CANADA_TECH_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in CANADA_TECH_KEYWORDS) + r")\b", re.I
)

# Role & location regex filters (covers SWE, Cloud, CSA, Solutions, PM/TPM, IT — Intern/Co-op, 2027 & New Grad/Early Career)
EARLY_CAREER_RE = re.compile(
    r"\b(intern|internship|co-op|coop|winter\s*2027|summer\s*2027|spring\s*2027|"
    r"fall\s*2027|2027|new grad|new graduate|university grad|university|"
    r"campus|early career|early in profession|entry level|entry-level|junior|"
    r"student|graduate|aspire|apm|rpm|rotational|ic1|ic2|l59|l60|"
    r"associate\s+(product|technical|cloud|solutions?|customer|program|it|systems?|support|consultant)|"
    r"(cloud|software|solutions?|customer|systems?|it|support|security|network)\s+(engineer|architect|specialist|analyst|developer)\s+(i|1))\b",
    re.I,
)
SENIOR_EXCLUDE_RE = re.compile(
    r"\b(senior|sr\.?|staff|principal|director|vp|vice president|head of|"
    r"distinguished|lead|chief|group product manager|engineering manager|"
    r"senior manager|account manager|sales manager|enterprise architect|"
    r"ii|iii|iv|v)\b",
    re.I,
)
CANADA_LOC_RE = re.compile(
    r"\b(canada|ontario|toronto|mississauga|markham|ottawa|kanata|waterloo|"
    r"brampton|north york|gta|vancouver|burnaby|montreal|quebec|winnipeg|"
    r"british columbia|remote)\b|,\s*(ON|BC|QC|AB)\b",
    re.I,
)
US_LOC_RE = re.compile(
    r"\b(united states|usa|u\.s\.|california|new york|seattle|austin|boston|"
    r"san francisco|mountain view|menlo park|cupertino|redmond|santa clara|"
    r"fremont|palo alto|sunnyvale|nyc|sf|remote)\b|,\s*(CA|NY|WA|TX|MA|VA|IL|CO|GA|NC|NJ|PA)\b",
    re.I,
)


def is_early_career(title: str) -> bool:
    return bool(EARLY_CAREER_RE.search(title)) and not bool(SENIOR_EXCLUDE_RE.search(title))


def is_valid_location(location: str, is_mag7: bool) -> bool:
    if not location:
        return True
    if CANADA_LOC_RE.search(location):
        return True
    if is_mag7 and US_LOC_RE.search(location):
        return True
    return False


def match_company(name: str):
    if MAG7_RE.search(name):
        return True, True  # matched, is_mag7
    if CANADA_TECH_RE.search(name):
        return True, False
    return False, False


def fetch_greenhouse():
    jobs = []
    for company, slug in GREENHOUSE_BOARDS.items():
        try:
            r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", timeout=TIMEOUT)
            if r.status_code != 200:
                continue
            for j in r.json().get("jobs", []):
                title = j.get("title", "")
                loc = (j.get("location") or {}).get("name", "")
                url = j.get("absolute_url", "")
                if url and is_early_career(title) and is_valid_location(loc, is_mag7=False):
                    jobs.append({
                        "id": f"gh:{slug}:{j.get('id')}",
                        "company": company,
                        "title": title,
                        "location": loc or "Unspecified",
                        "url": url,
                        "source": "Direct (Greenhouse)",
                    })
        except Exception as e:
            print(f"[Greenhouse error] {company}: {e}")
    return jobs


def fetch_ashby():
    jobs = []
    for company, slug in ASHBY_BOARDS.items():
        try:
            r = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=TIMEOUT)
            if r.status_code != 200:
                continue
            for j in r.json().get("jobs", []):
                title = j.get("title", "")
                loc = j.get("location", "") or ""
                url = j.get("jobUrl", "")
                if url and is_early_career(title) and is_valid_location(loc, is_mag7=False):
                    jobs.append({
                        "id": f"ashby:{slug}:{j.get('id')}",
                        "company": company,
                        "title": title,
                        "location": loc or "Unspecified",
                        "url": url,
                        "source": "Direct (Ashby)",
                    })
        except Exception as e:
            print(f"[Ashby error] {company}: {e}")
    return jobs


def fetch_lever():
    jobs = []
    for company, slug in LEVER_BOARDS.items():
        try:
            r = requests.get(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=TIMEOUT)
            if r.status_code != 200:
                continue
            for j in r.json():
                title = j.get("text", "")
                loc = (j.get("categories") or {}).get("location", "")
                url = j.get("hostedUrl", "")
                if url and is_early_career(title) and is_valid_location(loc, is_mag7=False):
                    jobs.append({
                        "id": f"lever:{slug}:{j.get('id')}",
                        "company": company,
                        "title": title,
                        "location": loc or "Unspecified",
                        "url": url,
                        "source": "Direct (Lever)",
                    })
        except Exception as e:
            print(f"[Lever error] {company}: {e}")
    return jobs


def fetch_microsoft():
    jobs = []
    endpoint = "https://apply.careers.microsoft.com/api/pcsx/search"
    for idx, (query, loc_filter) in enumerate(MICROSOFT_QUERIES):
        if idx > 0:
            time.sleep(1.5)  # Gentle pacing for Eightfold rate limits
        try:
            r = requests.get(
                endpoint,
                params={
                    "domain": "microsoft.com",
                    "query": query,
                    "location": loc_filter,
                    "start": 0,
                    "sort_by": "timestamp",
                },
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            if r.status_code in (403, 405, 429):
                print(f"[Microsoft rate-limited] HTTP {r.status_code}, backing off until next run.")
                break
            if r.status_code != 200:
                continue
            positions = (r.json().get("data") or {}).get("positions") or []
            for p in positions:
                title = p.get("name", "")
                locs = p.get("locations") or []
                loc_str = ", ".join(locs) if isinstance(locs, list) else str(locs)
                pos_url = p.get("positionUrl", "")
                url = f"https://apply.careers.microsoft.com{pos_url}" if pos_url.startswith("/") else pos_url
                if url and is_early_career(title) and is_valid_location(loc_str, is_mag7=True):
                    jobs.append({
                        "id": f"msft:{p.get('id') or url}",
                        "company": "Microsoft",
                        "title": title,
                        "location": loc_str or loc_filter,
                        "url": url,
                        "source": "Direct (Microsoft)",
                    })
        except Exception as e:
            print(f"[Microsoft error] {query}/{loc_filter}: {e}")
    return jobs


def fetch_simplify():
    jobs = []
    for label, feed_url in SIMPLIFY_FEEDS.items():
        try:
            r = requests.get(feed_url, timeout=TIMEOUT)
            if r.status_code != 200:
                continue
            for j in r.json():
                if not j.get("active", True) or not j.get("is_visible", True):
                    continue
                company = j.get("company_name", "")
                matched, is_mag7 = match_company(company)
                if not matched:
                    continue
                locs = j.get("locations") or []
                loc_str = ", ".join(locs) if isinstance(locs, list) else str(locs)
                if not is_valid_location(loc_str, is_mag7=is_mag7):
                    continue
                url = j.get("url", "")
                if not url:
                    continue
                jobs.append({
                    "id": f"simplify:{j.get('id') or url}",
                    "company": company,
                    "title": j.get("title", "Untitled Role"),
                    "location": loc_str or "Unspecified",
                    "url": url,
                    "source": f"Simplify ({label})",
                })
        except Exception as e:
            print(f"[Simplify error] {label}: {e}")
    return jobs


def send_email(subject: str, html_body: str):
    user = os.environ["EMAIL_USER"]
    password = os.environ["EMAIL_PASS"]

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = user
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(user, password)
        server.send_message(msg)


def main():
    first_run = not os.path.exists(SEEN_FILE)
    seen = set(json.load(open(SEEN_FILE))) if not first_run else set()

    all_jobs = (
        fetch_greenhouse()
        + fetch_ashby()
        + fetch_lever()
        + fetch_microsoft()
        + fetch_simplify()
    )

    # Deduplicate by URL across sources
    unique_jobs = {}
    for job in all_jobs:
        unique_jobs[job["url"]] = job

    new_jobs = [j for j in unique_jobs.values() if j["id"] not in seen and j["url"] not in seen]

    for j in unique_jobs.values():
        seen.add(j["id"])
        seen.add(j["url"])

    with open(SEEN_FILE, "w") as f:
        json.dump(sorted(seen), f, indent=2)

    if first_run:
        send_email(
            subject="Job Alert Bot Live — Tracking 81 Target Companies",
            html_body=(
                f"<p>Your bot is live and indexed <b>{len(unique_jobs)}</b> currently open matching roles "
                f"so your inbox won't get spammed with old postings.</p>"
                f"<p>From now on, any new 2027 Internship, Cloud/CSA, Solutions, IT, Product/TPM, or New Grad posting "
                f"from your 81 target companies will be emailed here automatically.</p>"
            ),
        )
        print(f"Bootstrapped {len(unique_jobs)} existing jobs.")
        return

    if not new_jobs:
        print("No new jobs found.")
        return

    rows = []
    for j in new_jobs:
        rows.append(
            f"<li><b>{html.escape(j['company'])}</b> — "
            f"<a href='{html.escape(j['url'])}'>{html.escape(j['title'])}</a> "
            f"({html.escape(j['location'])}) <i>[{html.escape(j['source'])}]</i></li>"
        )

    body = f"<h3>{len(new_jobs)} New Matching Role(s) Posted</h3><ul>{''.join(rows)}</ul>"
    send_email(f"🚨 {len(new_jobs)} New Tech Role(s): {new_jobs[0]['company']}", body)
    print(f"Sent alert for {len(new_jobs)} new jobs.")


if __name__ == "__main__":
    main()
