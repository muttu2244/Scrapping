#!/usr/bin/env python3
"""
India AI/ML Job Scraper — 0 cost, 24-hour freshness, no-login sources
====================================================================
STATUS OF EACH BOARD (tested live, no-login, from this machine):
  LinkedIn  -> WORKS via public search + f_TPR=r86400 (past 24h), ~60 jobs/query.
               IP rate-limited: bursts return 429. Handled with backoff; after that
               LinkedIn is skipped for the rest of the run.
  Naukri    -> BLOCKED. https://www.naukri.com/jobapi/v3/search answers
               406 {"message":"recaptcha required"} to any non-browser client,
               with or without appid/systemid/Referer/Origin headers. Akamai.
  Indeed    -> BLOCKED. Official RSS (in.indeed.com/rss?fromage=1) and HTML both
               return 403 from Cloudflare. No free scrape path.
  Google    -> BLOCKED. Consent wall + 429.

GETTING ALL THREE FOR FREE (the only legitimate 0-cost route):
  Use a free aggregator key instead of scraping. One request returns listings that
  are republished from LinkedIn / Naukri / Indeed / TimesJobs / Monster India, so you
  get all three boards with no bot-fighting and no ban risk.

  * Adzuna  (free key, India endpoint, max_days_old=1)  -> https://developer.adzuna.com/
        export ADZUNA_APP_ID=...   ADZUNA_APP_KEY=...
  * Jooble  (free key per country, 100 req/day)         -> https://in.jooble.org/api/about
        export JOOBLE_API_KEY=...  (optional JOOBLE_DOMAIN, default in.jooble.org)
  * Careerjet (free publisher key, India locale)        -> https://www.careerjet.com/partners/

  Keys are free and self-serve. Without keys those adapters no-op silently, and the
  scraper still runs on LinkedIn + ATS feeds.

APIFY (opt-in, paid, uses your existing Apify account):
  - python job_scraper.py --apify   # real per-board feeds, no IP ban risk, 24h filters
  - Needs APIFY_TOKEN (console.apify.com -> Settings -> API & Integrations).
  - Free plan gives $5/mo; this workload costs roughly $3-5/mo at 15+yr AI/ML scope.

SCALING PAST FREE LIMITS:
  - Paid: SerpAPI ($50/mo) for Google Jobs aggregation (covers all boards).
  - Or: residential proxies + stealth browser (playwright-stealth / undetected-chromedriver).

Usage:
    python job_scraper.py [--queries "AI ML Engineer" "MLOps"] [--output jobs.csv] [--delay 3]
    python job_scraper.py --skip-linkedin       # ATS + aggregators only
    python job_scraper.py --skip-ats            # boards only
    python job_scraper.py --skip-adzuna --skip-jooble
    python job_scraper.py --from-db             # re-export jobs.json/csv from jobs.db, no network
    python job_scraper.py --apify                # add Apify per-board feeds (needs APIFY_TOKEN)
    python job_scraper.py --apify --apify-max 50 # cap rows per query/board (protects the $5 credit)

Dependencies (already installed): requests, lxml
"""

import argparse
import csv
import hashlib
import json
import os
import random
import re
import sqlite3
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import requests
from lxml import html as lxml_html

# ---------------------------------------------------------------------------
# Load .env (optional, no python-dotenv dependency) so keys in .env work
# ---------------------------------------------------------------------------
def _load_dotenv(path=".env"):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except FileNotFoundError:
        pass

_load_dotenv()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DEFAULT_QUERIES = [
    "AI ML Engineer",
    "MLOps Engineer",
    "AI Architect",
    "Machine Learning Engineer",
    "Data Scientist AI",
    "AI Platform Engineer",
    "NLP Engineer",
    "Computer Vision Engineer",
]

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
]

ATS_COMPANIES = {
    "greenhouse": [
        "flipkart", "swiggy", "razorpay", "phonepe", "cred", "meesho",
        "groww", "zerodha", "dream11", "ola", "byjus", "unacademy",
        "freshworks", "zoho", "postman",
    ],
    "lever": [
        "freshworks", "zoho", "postman", "hasura", "chargebee",
        "razorpay", "cred",
    ],
}

DB_PATH = "jobs.db"
CSV_PATH = "jobs_last24h.csv"
JSON_PATH = "jobs_last24h.json"

# Free aggregator keys (optional). Each covers India and can return listings that
# originate on LinkedIn / Naukri / Indeed, without scraping those sites.
ADZUNA_APP_ID = os.environ.get("ADZUNA_APP_ID", "").strip()
ADZUNA_APP_KEY = os.environ.get("ADZUNA_APP_KEY", "").strip()
JOOBLE_API_KEY = os.environ.get("JOOBLE_API_KEY", "").strip()
JOOBLE_DOMAIN = os.environ.get("JOOBLE_DOMAIN", "in.jooble.org").strip()

# Apify (opt-in, paid). Free $5/mo credit; never print the token.
APIFY_TOKEN = os.environ.get("APIFY_TOKEN", "").strip()
APIFY_MAX_RESULTS = int(os.environ.get("APIFY_MAX_RESULTS", "100"))
APIFY_EXPERIENCE = os.environ.get("APIFY_EXPERIENCE", "").strip()
APIFY_NAUKRI_POSTED_WITHIN = os.environ.get("APIFY_NAUKRI_POSTED_WITHIN", "24 hours").strip()
APIFY_RATE_PER_1K = {"linkedin": 0.39, "naukri": 0.017, "indeed": 0.09}
APIFY_ACTORS = {
    "linkedin": os.environ.get("APIFY_ACTOR_LINKEDIN", "automly~linkedin-jobs-scraper").strip(),
    "naukri": os.environ.get("APIFY_ACTOR_NAUKRI", "anshumanatrey~naukri-jobs-search").strip(),
    "indeed": os.environ.get("APIFY_ACTOR_INDEED", "automly~indeed-jobs-scraper").strip(),
}

LOCATION = "Bangalore"
FRESH_HOURS = 24

# Set once LinkedIn starts returning 429 so the remaining queries don't hammer it.
_LINKEDIN_EXHAUSTED = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def random_ua():
    return random.choice(USER_AGENTS)


def make_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": random_ua(),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    })
    return s


def normalize(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def job_key(title, company, location):
    raw = f"{normalize(title)}|{normalize(company)}|{normalize(location)}"
    return hashlib.md5(raw.encode()).hexdigest()


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cutoff_utc(hours=FRESH_HOURS):
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def is_fresh(date_str, hours=FRESH_HOURS):
    """True when a board-supplied timestamp is within the freshness window.
    Returns None when the date cannot be parsed (caller decides what to do)."""
    if not date_str:
        return None
    text = str(date_str).strip().replace("Z", "+00:00")
    # Trim .NET-style 7-digit fractional seconds (Jooble) down to 6.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text)
    for candidate in (text, text[:19]):
        try:
            dt = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt >= cutoff_utc(hours)
    return None


def _fresh_or_unknown(date_str):
    """is_fresh() wrapper for board timestamps.

    Returns True/False/None. Date-only strings (no time component) are treated as
    'unknown' so we don't wrongly drop jobs whose time was truncated by a board."""
    if not date_str:
        return None
    text = str(date_str).strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return None
    return is_fresh(text)


# ---------------------------------------------------------------------------
# Source 1: LinkedIn public search (requests, no login)
# ---------------------------------------------------------------------------

def scrape_linkedin(session, query, delay=5):
    """
    LinkedIn public job search with f_TPR=r86400 (past 24h).
    No login required. IP rate-limited (not account bans).
    Returns ~60 jobs per query.
    """
    global _LINKEDIN_EXHAUSTED
    results = []
    if _LINKEDIN_EXHAUSTED:
        return results
    url = (
        f"https://www.linkedin.com/jobs/search/?keywords={quote_plus(query)}"
        f"&location=Bangalore%2C+India&f_TPR=r86400&position=1&pageNum=0"
    )
    try:
        time.sleep(delay + random.uniform(1, 3))
        resp = session.get(url, timeout=20)
        if resp.status_code == 429:
            wait = 45
            try:
                wait = min(int(resp.headers.get("Retry-After", 45)), 90)
            except (TypeError, ValueError):
                pass
            print(f"  [LinkedIn] Rate limited (429). Waiting {wait}s for one retry...")
            time.sleep(wait)
            resp = session.get(url, timeout=20)
            if resp.status_code in (429, 999):
                _LINKEDIN_EXHAUSTED = True
                print(f"  [LinkedIn] Still limited (HTTP {resp.status_code}). Skipping LinkedIn for this run.")
                return results
        if resp.status_code == 999:
            print(f"  [LinkedIn] Blocked (999). IP may be temporarily banned.")
            return results
        if resp.status_code != 200:
            print(f"  [LinkedIn] HTTP {resp.status_code}")
            return results

        tree = lxml_html.fromstring(resp.text)
        cards = tree.xpath("//div[contains(@class,'base-card') or contains(@class,'job-search-card')]")
        for card in cards:
            title_els = card.xpath(".//h3[contains(@class,'base-search-card__title')]")
            company_els = card.xpath(".//h4[contains(@class,'base-search-card__subtitle')]")
            location_els = card.xpath(".//span[contains(@class,'job-search-card__location')]")
            link_els = card.xpath(".//a[contains(@class,'base-card__full-link')]")
            title = title_els[0].text_content().strip() if title_els else ""
            company = company_els[0].text_content().strip() if company_els else ""
            location = location_els[0].text_content().strip() if location_els else "Bangalore, India"
            href = link_els[0].get("href", "") if link_els else ""
            if href:
                href = href.split("?")[0]
            if title:
                results.append({
                    "title": title,
                    "company": company,
                    "location": location,
                    "url": href,
                    "board": "linkedin",
                    "source": "linkedin_public",
                    "scraped_at": now_iso(),
                })
        print(f"  [LinkedIn] Found {len(results)} jobs for '{query}'")
    except Exception as e:
        print(f"  [LinkedIn] Error: {e}")
    return results


# ---------------------------------------------------------------------------
# Source 2: Public ATS feeds (zero risk, company-specific)
# ---------------------------------------------------------------------------

def scrape_greenhouse(session, company, delay=1.5):
    """Greenhouse public JSON API — no auth, no ban risk."""
    results = []
    api_url = f"https://boards-api.greenhouse.io/v1/boards/{company}/jobs"
    try:
        time.sleep(delay)
        resp = session.get(api_url, timeout=15)
        if resp.status_code != 200:
            return results
        data = resp.json()
        for job in data.get("jobs", []):
            title = job.get("title", "")
            location = job.get("location", {}).get("name", "Remote")
            loc_lower = location.lower()
            if "bangalore" in loc_lower or "bengaluru" in loc_lower or "india" in loc_lower:
                results.append({
                    "title": title,
                    "company": company.title(),
                    "location": location,
                    "url": job.get("absolute_url", ""),
                    "board": "greenhouse",
                    "source": "ats_feed",
                    "scraped_at": now_iso(),
                })
        if results:
            print(f"  [Greenhouse/{company}] Found {len(results)} India jobs")
    except Exception:
        pass
    return results


def scrape_lever(session, company, delay=1.5):
    """Lever public JSON API — no auth, no ban risk. Filters by 24h."""
    results = []
    api_url = f"https://api.lever.co/v0/postings/{company}?mode=json"
    try:
        time.sleep(delay)
        resp = session.get(api_url, timeout=15)
        if resp.status_code != 200:
            return results
        data = resp.json()
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
        for job in data:
            title = job.get("text", "")
            location = job.get("categories", {}).get("location", "Remote")
            created = job.get("createdAt", 0)
            if created:
                job_dt = datetime.fromtimestamp(created / 1000, tz=timezone.utc).replace(tzinfo=None)
                if job_dt < cutoff:
                    continue
            loc_lower = location.lower()
            if "bangalore" in loc_lower or "bengaluru" in loc_lower or "india" in loc_lower:
                results.append({
                    "title": title,
                    "company": company.title(),
                    "location": location,
                    "url": job.get("hostedUrl", ""),
                    "board": "lever",
                    "source": "ats_feed",
                    "scraped_at": now_iso(),
                })
        if results:
            print(f"  [Lever/{company}] Found {len(results)} recent India jobs")
    except Exception:
        pass
    return results


# ---------------------------------------------------------------------------
# Source 3: Naukri (best-effort, likely blocked)
# ---------------------------------------------------------------------------

def scrape_naukri(session, query, delay=4):
    """
    Naukri public search with jobAge=1 (last 1 day).
    WARNING: Naukri uses Akamai bot protection. This will likely return
    'Access Denied'. Included for completeness; expect 0 results.
    """
    results = []
    slug = query.lower().replace(" ", "-")
    api = (
        "https://www.naukri.com/jobapi/v3/search"
        f"?noOfResults=20&urlType=search_by_keyword&searchType=adv"
        f"&keyword={quote_plus(query)}&jobAge=1&pageNo=1"
    )
    headers = {
        "appid": "109",
        "systemid": "Naukri",
        "Accept": "application/json",
        "Referer": f"https://www.naukri.com/{slug}-jobs-in-bangalore",
        "Origin": "https://www.naukri.com",
    }
    try:
        time.sleep(delay + random.uniform(1, 2))
        resp = session.get(api, headers=headers, timeout=20)
        if resp.status_code == 406 and "recaptcha" in resp.text.lower():
            print("  [Naukri] Blocked: Akamai demands a reCAPTCHA token (HTTP 406).")
            return results
        if resp.status_code != 200:
            print(f"  [Naukri] HTTP {resp.status_code} (likely blocked by Akamai)")
            return results
        data = resp.json()
        for job in data.get("jobDetails", []):
            title = job.get("title", "")
            if not title:
                continue
            location = "Bangalore"
            for ph in job.get("placeholders", []) or []:
                if str(ph.get("type", "")).lower() == "location":
                    location = ph.get("label", location)
                    break
            url = job.get("jdURL", "")
            if url and url.startswith("/"):
                url = "https://www.naukri.com" + url
            results.append({
                "title": title,
                "company": job.get("companyName", ""),
                "location": location,
                "url": url,
                "posted_at": job.get("createdDate", ""),
                "board": "naukri",
                "source": "naukri_api",
                "scraped_at": now_iso(),
            })
        print(f"  [Naukri] Found {len(results)} jobs for '{query}' (jobAge=1)")
    except Exception as e:
        print(f"  [Naukri] Error: {e}")
    return results


# ---------------------------------------------------------------------------
# Source 3: Adzuna (free key, India) — republishes LinkedIn/Naukri/Indeed listings
# ---------------------------------------------------------------------------

def scrape_adzuna(session, query, delay=2):
    """Adzuna India search API. Free key, max_days_old=1 = last 24h."""
    if not (ADZUNA_APP_ID and ADZUNA_APP_KEY):
        return []
    results = []
    url = "https://api.adzuna.com/v1/api/jobs/in/search/1"
    params = {
        "app_id": ADZUNA_APP_ID,
        "app_key": ADZUNA_APP_KEY,
        "what": query,
        "where": LOCATION,
        "max_days_old": 1,
        "results_per_page": 50,
        "sort_by": "date",
    }
    try:
        time.sleep(delay)
        resp = session.get(url, params=params, timeout=25,
                           headers={"Accept": "application/json"})
        if resp.status_code != 200:
            print(f"  [Adzuna] HTTP {resp.status_code}: {resp.text[:120]}")
            return results
        data = resp.json()
        for job in data.get("results", []):
            posted = job.get("created", "")
            if is_fresh(posted) is False:
                continue
            title = job.get("title", "")
            if not title:
                continue
            results.append({
                "title": re.sub(r"\s+", " ", title).strip(),
                "company": (job.get("company") or {}).get("display_name", ""),
                "location": (job.get("location") or {}).get("display_name", LOCATION),
                "url": job.get("redirect_url", ""),
                "posted_at": posted,
                "board": "adzuna",
                "source": "adzuna_api",
                "scraped_at": now_iso(),
            })
        print(f"  [Adzuna] Found {len(results)} last-24h jobs for '{query}'")
    except Exception as e:
        print(f"  [Adzuna] Error: {e}")
    return results


# ---------------------------------------------------------------------------
# Source 4: Jooble (free key, India) — republishes Naukri/Indeed/LinkedIn listings
# ---------------------------------------------------------------------------

def scrape_jooble(session, query, delay=2):
    """Jooble REST API: POST https://in.jooble.org/api/{key}. Free 100 req/day."""
    if not JOOBLE_API_KEY:
        return []
    results = []
    url = f"https://{JOOBLE_DOMAIN}/api/{JOOBLE_API_KEY}"
    try:
        time.sleep(delay)
        resp = session.post(url, json={"keywords": query, "location": LOCATION},
                            timeout=25, headers={"Content-Type": "application/json"})
        if resp.status_code != 200:
            print(f"  [Jooble] HTTP {resp.status_code}: {resp.text[:120]}")
            return results
        data = resp.json()
        for job in data.get("jobs", []):
            updated = job.get("updated", "")
            if is_fresh(updated) is False:
                continue
            title = job.get("title", "")
            if not title:
                continue
            results.append({
                "title": re.sub(r"\s+", " ", title).strip(),
                "company": job.get("company", ""),
                "location": job.get("location", LOCATION),
                "url": job.get("link", ""),
                "posted_at": updated,
                "board": f"jooble:{job.get('source', '').strip()}" if job.get("source") else "jooble",
                "source": "jooble_api",
                "scraped_at": now_iso(),
            })
        print(f"  [Jooble] Found {len(results)} last-24h jobs for '{query}' (total listed: {data.get('totalCount', '?')})")
    except Exception as e:
        print(f"  [Jooble] Error: {e}")
    return results


# ---------------------------------------------------------------------------
# Source 5: Apify actors (opt-in, paid) - real per-board feeds, no IP ban risk
# ---------------------------------------------------------------------------

def _apify_call(session, actor_id, run_input, timeout=300):
    """Run an Apify actor synchronously and return its dataset items (list)."""
    if not APIFY_TOKEN:
        return None
    url = f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
    try:
        resp = session.post(
            url,
            json=run_input,
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {APIFY_TOKEN}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
    except requests.Timeout:
        print(f"  [Apify] {actor_id.split('~')[-1]}: timed out after {timeout}s (run may still finish in Apify Console)")
        return None
    except Exception as e:
        print(f"  [Apify] {actor_id.split('~')[-1]}: request failed: {e}")
        return None

    if resp.status_code == 401:
        print("  [Apify] 401 Unauthorized - APIFY_TOKEN is wrong/revoked (console.apify.com -> Settings -> API & Integrations).")
        return None
    if resp.status_code == 402:
        print("  [Apify] 402 Payment required - the free $5 monthly credit is used up; resets next month.")
        return None
    if resp.status_code not in (200, 201):
        detail = re.sub(r"\s+", " ", resp.text or "")[:200]
        if APIFY_TOKEN:
            detail = detail.replace(APIFY_TOKEN, "***")
        print(f"  [Apify] HTTP {resp.status_code}: {detail}")
        return None
    try:
        data = resp.json()
    except ValueError:
        print("  [Apify] Response was not JSON.")
        return None
    if isinstance(data, dict):
        data = data.get("items") or data.get("jobs") or data.get("results") or []
    if not isinstance(data, list):
        return []
    return data


def scrape_apify_linkedin(session, query, max_results=APIFY_MAX_RESULTS, timeout=300):
    data = _apify_call(session, APIFY_ACTORS["linkedin"], {
        "keywords": query,
        "location": "Bangalore, India",
        "geoId": "102713980",  # India
        "timePosted": "past-24h",
        "sortBy": "date",
        "maxResults": max_results,
        "fetchDetails": False,
        "scrapeCompany": False,
    }, timeout)
    if not data:
        return []
    results = []
    for job in data:
        title = (job.get("title") or "").strip()
        if not title:
            continue
        posted = job.get("postedDate") or ""
        if _fresh_or_unknown(posted) is False:
            continue
        results.append({
            "title": re.sub(r"\s+", " ", title).strip(),
            "company": job.get("company", "") or "",
            "location": job.get("location") or "Bangalore, India",
            "url": job.get("jobUrl", "") or "",
            "posted_at": posted,
            "board": "linkedin",
            "source": "apify_linkedin",
            "scraped_at": now_iso(),
        })
    print(f"  [Apify/LinkedIn] Found {len(results)} last-24h jobs for '{query}'")
    return results


def scrape_apify_naukri(session, query, max_results=APIFY_MAX_RESULTS, timeout=300):
    run_input = {
        "searchTerms": [query],
        "location": [LOCATION],
        "postedWithin": APIFY_NAUKRI_POSTED_WITHIN,
        "maxJobs": max_results,
        "includeDetails": False,
    }
    if APIFY_EXPERIENCE:
        run_input["experienceYears"] = APIFY_EXPERIENCE
    data = _apify_call(session, APIFY_ACTORS["naukri"], run_input, timeout)
    if not data:
        return []
    results = []
    for job in data:
        title = (job.get("title") or "").strip()
        if not title:
            continue
        posted = job.get("postedAt") or ""
        if _fresh_or_unknown(posted) is False:
            continue
        loc = job.get("location") or LOCATION
        results.append({
            "title": re.sub(r"\s+", " ", title).strip(),
            "company": job.get("company", "") or "",
            "location": loc,
            "url": job.get("jobUrl", "") or job.get("applyUrl", "") or "",
            "posted_at": posted,
            "board": "naukri",
            "source": "apify_naukri",
            "scraped_at": now_iso(),
        })
    print(f"  [Apify/Naukri] Found {len(results)} last-24h jobs for '{query}'")
    return results


def scrape_apify_indeed(session, query, max_results=APIFY_MAX_RESULTS, timeout=300):
    data = _apify_call(session, APIFY_ACTORS["indeed"], {
        "scrapeType": "jobs",
        "keywords": [query],
        "location": "Bangalore, Karnataka",
        "country": "IN",
        "maxResults": max_results,
        "includeDetails": False,
        "datePosted": "1",
        "proxyConfiguration": {"useApifyProxy": True},
    }, timeout)
    if not data:
        return []
    results = []
    for job in data:
        title = (job.get("title") or "").strip()
        if not title:
            continue
        posted = job.get("postedAt") or job.get("listedAt") or ""
        if _fresh_or_unknown(posted) is False:
            continue
        results.append({
            "title": re.sub(r"\s+", " ", title).strip(),
            "company": job.get("companyName", "") or "",
            "location": job.get("location") or "Bangalore, India",
            "url": job.get("url", "") or "",
            "posted_at": posted,
            "board": "indeed",
            "source": "apify_indeed",
            "scraped_at": now_iso(),
        })
    print(f"  [Apify/Indeed] Found {len(results)} last-24h jobs for '{query}'")
    return results


# ---------------------------------------------------------------------------
# Deduplication & Storage
# ---------------------------------------------------------------------------

def deduplicate(jobs):
    seen = set()
    unique = []
    for job in jobs:
        key = job_key(job.get("title", ""), job.get("company", ""), job.get("location", ""))
        if key not in seen:
            seen.add(key)
            job["id"] = key
            unique.append(job)
    return unique


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            title TEXT,
            company TEXT,
            location TEXT,
            url TEXT,
            board TEXT,
            source TEXT,
            scraped_at TEXT,
            first_seen TEXT,
            last_seen TEXT
        )
    """)
    conn.commit()
    return conn


def store_jobs(conn, jobs):
    now = now_iso()
    new_count = 0
    for job in jobs:
        existing = conn.execute("SELECT id FROM jobs WHERE id=?", (job["id"],)).fetchone()
        if existing:
            conn.execute("UPDATE jobs SET last_seen=? WHERE id=?", (now, job["id"]))
        else:
            conn.execute(
                "INSERT INTO jobs (id, title, company, location, url, board, source, scraped_at, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (job["id"], job.get("title"), job.get("company"), job.get("location"),
                 job.get("url"), job.get("board"), job.get("source"), job.get("scraped_at"), now, now),
            )
            new_count += 1
    conn.commit()
    return new_count


def load_jobs_from_db():
    """Read every stored job back out, newest activity first (no network calls)."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, title, company, location, url, board, source, scraped_at, "
        "first_seen, last_seen FROM jobs ORDER BY last_seen DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def export_csv(jobs, path=CSV_PATH):
    if not jobs:
        print("No jobs to export.")
        return
    fieldnames = ["id", "title", "company", "location", "url", "board", "source", "scraped_at"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(jobs)
    print(f"Exported {len(jobs)} jobs to {path}")


def export_json(jobs, path=JSON_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(jobs, f, indent=2, ensure_ascii=False)
    print(f"Exported {len(jobs)} jobs to {path}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="India AI/ML Job Scraper (0 cost, 24h freshness)")
    parser.add_argument("--queries", nargs="+", default=DEFAULT_QUERIES, help="Search queries")
    parser.add_argument("--output", default=CSV_PATH, help="CSV output path")
    parser.add_argument("--delay", type=float, default=3.0, help="Base delay between requests (seconds)")
    parser.add_argument("--skip-linkedin", action="store_true", help="Skip LinkedIn scraping")
    parser.add_argument("--skip-naukri", action="store_true", help="Skip Naukri (blocked anyway)")
    parser.add_argument("--skip-ats", action="store_true", help="Skip ATS feed scraping")
    parser.add_argument("--skip-adzuna", action="store_true", help="Skip Adzuna aggregator (needs ADZUNA_APP_ID/KEY)")
    parser.add_argument("--skip-jooble", action="store_true", help="Skip Jooble aggregator (needs JOOBLE_API_KEY)")
    parser.add_argument("--proxy", default=None, help="HTTP proxy URL")
    parser.add_argument("--from-db", action="store_true",
                        help="Skip scraping; re-export JSON/CSV from jobs.db")
    parser.add_argument("--apify", action="store_true",
                        help="Add Apify per-board feeds (LinkedIn/Naukri/Indeed); needs APIFY_TOKEN")
    parser.add_argument("--apify-max", type=int, default=APIFY_MAX_RESULTS,
                        help=f"Max rows per query/board for Apify (default {APIFY_MAX_RESULTS})")
    args = parser.parse_args()

    # --- Offline re-export: rebuild the output files from what is already stored ---
    if args.from_db:
        jobs = load_jobs_from_db()
        print(f"Loaded {len(jobs)} jobs from {DB_PATH} (no network calls)")
        export_csv(jobs, args.output)
        export_json(jobs, JSON_PATH)
        counts = Counter(j.get("board", "unknown") for j in jobs)
        print("\n--- Summary by board ---")
        for board, count in counts.most_common():
            print(f"  {board}: {count}")
        return

    session = make_session()
    if args.proxy:
        session.proxies = {"http": args.proxy, "https": args.proxy}

    all_jobs = []

    print("=" * 60)
    print("India AI/ML Job Scraper — 0 cost, 24h freshness")
    print(f"Queries: {args.queries}")
    print(f"Started: {now_iso()}")
    print("=" * 60)

    # --- Free aggregators first: they cover Naukri/Indeed/LinkedIn listings ---
    if not args.skip_adzuna:
        if ADZUNA_APP_ID and ADZUNA_APP_KEY:
            print("\n[1/6] Adzuna India API (free key, max_days_old=1)...")
            for q in args.queries:
                print(f"\n  Query: '{q}'")
                all_jobs.extend(scrape_adzuna(session, q, delay=args.delay))
        else:
            print("\n[1/6] Adzuna skipped: set ADZUNA_APP_ID + ADZUNA_APP_KEY (free at developer.adzuna.com)")

    if not args.skip_jooble:
        if JOOBLE_API_KEY:
            print(f"\n[2/6] Jooble API @ {JOOBLE_DOMAIN} (free key)...")
            for q in args.queries:
                print(f"\n  Query: '{q}'")
                all_jobs.extend(scrape_jooble(session, q, delay=args.delay))
        else:
            print("\n[2/6] Jooble skipped: set JOOBLE_API_KEY (free at in.jooble.org/api/about)")

    # --- Apify per-board feeds (opt-in, paid) ---
    if args.apify:
        if not APIFY_TOKEN:
            print("\n[Apify] Skipped: set APIFY_TOKEN (free at console.apify.com -> Settings -> API & Integrations)")
        else:
            print(f"\n[3/6] Apify per-board actors (past 24h, max {args.apify_max}/query/board)...")
            apify_counts = {"linkedin": 0, "naukri": 0, "indeed": 0}
            for q in args.queries:
                print(f"\n  Query: '{q}'")
                r = scrape_apify_linkedin(session, q, max_results=args.apify_max)
                all_jobs.extend(r); apify_counts["linkedin"] += len(r)
                r = scrape_apify_naukri(session, q, max_results=args.apify_max)
                all_jobs.extend(r); apify_counts["naukri"] += len(r)
                r = scrape_apify_indeed(session, q, max_results=args.apify_max)
                all_jobs.extend(r); apify_counts["indeed"] += len(r)
            est = (apify_counts["linkedin"] * APIFY_RATE_PER_1K["linkedin"]
                   + apify_counts["naukri"] * APIFY_RATE_PER_1K["naukri"]
                   + apify_counts["indeed"] * APIFY_RATE_PER_1K["indeed"]) / 1000.0
            print(f"\n  [Apify] pulled {sum(apify_counts.values())} rows "
                  f"(linkedin={apify_counts['linkedin']}, naukri={apify_counts['naukri']}, indeed={apify_counts['indeed']}); "
                  f"est. cost ${est:.4f} at Free-tier rates")

    # --- LinkedIn public search ---
    if not args.skip_linkedin:
        print("\n[4/6] LinkedIn public search (f_TPR=r86400, past 24h)...")
        for q in args.queries:
            if _LINKEDIN_EXHAUSTED:
                break
            print(f"\n  Query: '{q}'")
            all_jobs.extend(scrape_linkedin(session, q, delay=args.delay))

    # --- Naukri direct (documented as blocked; kept for when it unblocks) ---
    if not args.skip_naukri:
        print("\n[5/6] Naukri search API (jobAge=1, expect 406 reCAPTCHA)...")
        for q in args.queries[:2]:  # Do not hammer a blocked endpoint
            print(f"\n  Query: '{q}'")
            all_jobs.extend(scrape_naukri(session, q, delay=args.delay))

    # --- ATS feeds ---
    if not args.skip_ats:
        print("\n[6/6] Public ATS feeds (Greenhouse/Lever)...")
        for company in ATS_COMPANIES["greenhouse"]:
            all_jobs.extend(scrape_greenhouse(session, company, delay=1))
        for company in ATS_COMPANIES["lever"]:
            all_jobs.extend(scrape_lever(session, company, delay=1))

    # --- Deduplicate ---
    print("\n" + "=" * 60)
    print(f"Raw jobs collected: {len(all_jobs)}")
    unique_jobs = deduplicate(all_jobs)
    print(f"Unique jobs after dedup: {len(unique_jobs)}")

    # --- Store in SQLite ---
    conn = init_db()
    new_count = store_jobs(conn, unique_jobs)
    print(f"New jobs (not seen before): {new_count}")
    conn.close()

    # --- Export ---
    export_csv(unique_jobs, args.output)
    export_json(unique_jobs, JSON_PATH)

    # --- Summary by board ---
    print("\n--- Summary by board ---")
    board_counts = Counter(j.get("board", "unknown") for j in unique_jobs)
    for board, count in board_counts.most_common():
        print(f"  {board}: {count}")

    print(f"\nDone. {len(unique_jobs)} unique jobs saved.")
    print(f"  CSV:  {args.output}")
    print(f"  JSON: {JSON_PATH}")
    print(f"  DB:   {DB_PATH}")
    print(f"\nQuery last 24h: SELECT * FROM jobs WHERE first_seen > datetime('now','-1 day')")


if __name__ == "__main__":
    main()
