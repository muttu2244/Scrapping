#!/usr/bin/env python3
"""
ATS Resolver — turn board links into employer application forms
===============================================================
Input : ai_jobs_last24h.json  (the AI-only, senior-sorted shortlist)
Output: ats_jobs.json + ats_jobs.csv

WHY THIS EXISTS
---------------
The 261 AI jobs come from LinkedIn / Naukri / Indeed. Those links are dead ends for
autofill: applying through them needs a board login, and board automation is exactly
what gets an account restricted. The employer's own ATS form is the safe place to
type into, because it is ordinary use of Greenhouse / Lever / Ashby / Workday.

HOW IT FINDS THE EMPLOYER FORM (no login, no keys, no browser)
-------------------------------------------------------------
1. Direct        : the job URL already points at an ATS host -> classify it.
2. Board lookup  : guess the company's public ATS slug and read the board's public
                   JSON API, then title-match the posting on that board.
                     Greenhouse       boards-api.greenhouse.io/v1/boards/{slug}/jobs
                     Lever            api.lever.co/v0/postings/{slug}?mode=json
                     Ashby            api.ashbyhq.com/posting-api/job-board/{slug}
                     SmartRecruiters  api.smartrecruiters.com/v1/companies/{slug}/postings
                   These endpoints are public, unauthenticated and free. A hit gives the
                   employer's real job URL + apply URL.
3. Board page    : --probe-boards fetches the LinkedIn/Naukri/Indeed page and looks for
                   an external apply link. Off by default on purpose: LinkedIn answers
                   429 and Indeed answers 401 'Authenticating...' to a no-login client,
                   and Naukri's page carries no external apply URL (verified). Turning it
                   on only costs time; it cannot get an account banned because nothing
                   is logged in, but it can get the IP rate-limited.

ACCOUNT SAFETY
--------------
Nothing here logs in anywhere. Job boards never see a session, so there is no account
to suspend. The realistic failure mode is an IP-level 429 — handled by caching results
and by the small request budget below.

Usage:
    python resolve_ats.py                        # resolve everything, use cache
    python resolve_ats.py --limit 12             # smoke test on the first 12 jobs
    python resolve_ats.py --fillable-only        # only rows the userscript can fill
    python resolve_ats.py --refresh              # ignore the cache
    python resolve_ats.py --probe-boards         # also try the board page (slow, low yield)
    python resolve_ats.py --workers 4 --delay 0.15

Dependencies: requests (already installed). No other packages.
"""

import argparse
import csv
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

INPUT_PATH = "ai_jobs_last24h.json"
OUTPUT_PATH = "ats_jobs.json"
CSV_PATH = "ats_jobs.csv"
CACHE_PATH = ".ats_cache.json"
CACHE_TTL_SECONDS = 7 * 24 * 3600

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]

# Host fragments -> ATS kind. Ordered: first match wins.
ATS_HOSTS = [
    ("greenhouse.io", "greenhouse"),
    ("lever.co", "lever"),
    ("ashbyhq.com", "ashby"),
    ("smartrecruiters.com", "smartrecruiters"),
    ("myworkdayjobs.com", "workday"),
    ("workday.com", "workday"),
    ("taleo.net", "taleo"),
    ("icims.com", "icims"),
    ("successfactors.com", "successfactors"),
    ("jobvite.com", "jobvite"),
    ("recruitee.com", "recruitee"),
    ("bamboohr.com", "bamboohr"),
    ("zohorecruit", "zohorecruit"),
    ("darwinbox", "darwinbox"),
    ("keka.com", "keka"),
    ("rippling-ats.com", "rippling"),
]

BOARD_HOSTS = [
    ("linkedin.com", "linkedin"),
    ("naukri.com", "naukri"),
    ("indeed.com", "indeed"),
    ("foundit.in", "foundit"),
    ("monsterindia.com", "monster"),
    ("timesjobs.com", "timesjobs"),
    ("glassdoor", "glassdoor"),
    ("naukri", "naukri"),
]

# ATS kinds the in-browser autofiller can actually fill (see SKILLS.md).
FILLABLE = {"greenhouse", "lever", "ashby", "smartrecruiters", "recruitee", "bamboohr"}
PARTIAL = {"workday", "icims", "jobvite", "taleo", "successfactors", "zohorecruit"}

# Company-name noise that never appears in an ATS slug.
COMPANY_NOISE = {
    "pvt", "pvt.", "private", "ltd", "ltd.", "limited", "llp", "inc", "inc.", "llc",
    "corp", "corp.", "corporation", "company", "co", "co.", "plc", "gmbh", "sa",
    "technologies", "technology", "solutions", "solution", "systems", "system",
    "services", "service", "consulting", "consultancy", "group", "global",
    "india", "indian", "in", "the", "and", "&", "of", "for", "na",
    "accelerations", "acceleration", "center", "centre", "software", "labs", "lab",
    "international", "enterprises", "enterprise", "infotech", "infosystems",
}

TITLE_STOPWORDS = {
    "the", "a", "an", "of", "for", "and", "or", "in", "at", "to", "with", "on",
    "job", "role", "opening", "hiring", "urgent", "immediate", "required", "wanted",
    "senior", "sr", "jr", "junior", "lead", "i", "ii", "iii", "iv",
    # ad-speak that boards paste onto titles; none of it appears on an ATS posting
    "opportunity", "position", "vacancy", "walkin", "walk", "multiple", "apply",
    "now", "new", "years", "yrs", "exp", "experience", "pan", "across", "all",
}

# Domain words that must overlap for a match to count. Without this, a generic
# 'Data Engineer' posting can match an 'ML Engineer' scraped title.
ANCHORS = {"ai", "ml", "machine", "learning", "data", "architect", "mlops",
           "llm", "genai", "neural", "nlp", "vision", "deep", "intelligence"}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENTS[0],
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return s


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def host_of(url):
    try:
        return (urlparse(url).netloc or "").lower()
    except ValueError:
        return ""


def classify_url(url):
    """Return (ats_kind, board_kind). Both may be None."""
    host = host_of(url)
    for frag, kind in ATS_HOSTS:
        if frag in host:
            return kind, None
    for frag, kind in BOARD_HOSTS:
        if frag in host:
            return None, kind
    return None, None


def apply_url_for(kind, url):
    """The URL that lands on the actual form rather than the job description."""
    if kind == "lever":
        return url.rstrip("/") + "/apply" if not url.rstrip("/").endswith("/apply") else url
    if kind == "greenhouse":
        # job-boards.greenhouse.io/<board>/jobs/<id> renders the form inline;
        # the ?gh_jid= embed form is the cleanest target when only an id is known.
        return url
    return url


# ---------------------------------------------------------------------------
# Company -> ATS slug
# ---------------------------------------------------------------------------

def company_tokens(company):
    text = (company or "").lower()
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return [t for t in text.split() if t]


def slug_variants(company, max_variants=6):
    """Candidate ATS slugs, most likely first. Bounded so request count stays small."""
    toks = company_tokens(company)
    if not toks:
        return []
    core = [t for t in toks if t not in COMPANY_NOISE]
    if not core:
        core = toks
    cands = []

    def add(value):
        value = re.sub(r"[^a-z0-9-]", "", value.replace(" ", "-")).strip("-")
        if value and value not in cands and len(value) > 1:
            cands.append(value)

    add("".join(core))
    add("-".join(core))
    add(core[0] + "".join(core[1:]))
    if len(core) > 1:
        add("".join(core[:2]))
        add("".join(core[:-1]))
    add("".join(toks[:2]))
    add(core[0])
    return cands[:max_variants]


# ---------------------------------------------------------------------------
# Public ATS board APIs
# ---------------------------------------------------------------------------

def _get_json(session, url, timeout=20):
    try:
        r = session.get(url, timeout=timeout)
    except requests.RequestException:
        return None, None
    if r.status_code != 200:
        return r.status_code, None
    try:
        return 200, r.json()
    except ValueError:
        return 200, None


def fetch_greenhouse(session, slug):
    code, data = _get_json(session, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=false")
    if code != 200 or not isinstance(data, dict):
        return None
    jobs = [{"title": j.get("title", ""), "url": j.get("absolute_url", ""),
             "location": (j.get("location") or {}).get("name", "")}
            for j in data.get("jobs", []) if j.get("absolute_url")]
    board = f"https://job-boards.greenhouse.io/{slug}"
    return {"provider": "greenhouse", "slug": slug, "board_url": board, "jobs": jobs}


def fetch_lever(session, slug):
    code, data = _get_json(session, f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if code != 200 or not isinstance(data, list):
        return None
    jobs = []
    for j in data:
        host = j.get("hostedUrl") or j.get("applyUrl")
        if not host:
            continue
        cats = j.get("categories") or {}
        jobs.append({"title": j.get("text", ""), "url": host,
                     "apply_url": j.get("applyUrl", ""),
                     "location": cats.get("location", "")})
    board = f"https://jobs.lever.co/{slug}"
    return {"provider": "lever", "slug": slug, "board_url": board, "jobs": jobs}


def fetch_ashby(session, slug):
    code, data = _get_json(session, f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    if code != 200 or not isinstance(data, dict):
        return None
    jobs = []
    for j in data.get("jobs", []):
        if not j.get("jobUrl"):
            continue
        jobs.append({"title": j.get("title", ""), "url": j.get("jobUrl", ""),
                     "apply_url": j.get("applyUrl", ""), "location": j.get("location", "")})
    board = f"https://jobs.ashbyhq.com/{slug}"
    return {"provider": "ashby", "slug": slug, "board_url": board, "jobs": jobs}


def fetch_smartrecruiters(session, slug):
    code, data = _get_json(session,
                           f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100")
    if code != 200 or not isinstance(data, dict):
        return None
    if not data.get("totalFound"):
        return None  # SR answers 200 + totalFound 0 for unknown tenants
    jobs = []
    for j in data.get("content", []):
        if not j.get("id"):
            continue
        loc = j.get("location") or {}
        place = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
        jobs.append({"title": j.get("name", ""),
                     "url": f"https://jobs.smartrecruiters.com/{slug}/{j['id']}",
                     "location": place})
    board = f"https://jobs.smartrecruiters.com/{slug}"
    return {"provider": "smartrecruiters", "slug": slug, "board_url": board, "jobs": jobs}


PROVIDERS = [
    ("greenhouse", fetch_greenhouse),
    ("lever", fetch_lever),
    ("ashby", fetch_ashby),
    ("smartrecruiters", fetch_smartrecruiters),
]


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

class Cache:
    def __init__(self, path=CACHE_PATH, ttl=CACHE_TTL_SECONDS, refresh=False):
        self.path = path
        self.ttl = ttl
        self.refresh = refresh
        self.data = {}
        self.dirty = False
        if not refresh:
            try:
                with open(path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except (FileNotFoundError, ValueError):
                self.data = {}

    def get(self, key):
        if self.refresh:
            return None
        entry = self.data.get(key)
        if not entry:
            return None
        if time.time() - entry.get("ts", 0) > self.ttl:
            return None
        return entry.get("value")

    def set(self, key, value):
        self.data[key] = {"ts": time.time(), "value": value}
        self.dirty = True

    def save(self):
        if not self.dirty:
            return
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False)
        except OSError as e:
            print(f"  ! cache not saved: {e}")


# ---------------------------------------------------------------------------
# Title matching
# ---------------------------------------------------------------------------

def title_tokens(text):
    text = (text or "").lower()
    text = re.sub(r"\d+\s*(?:-|to)\s*\d+\s*(?:years?|yrs?)", " ", text)
    text = re.sub(r"[^a-z0-9+#/.]+", " ", text)
    toks = set()
    for t in text.split():
        t = t.strip("./")
        if len(t) < 2 or t in TITLE_STOPWORDS or t.isdigit():
            continue
        toks.add(t)
    return toks


def title_score(wanted, candidate, company=""):
    """How much of the scraped title the ATS posting actually covers.

    Scoring the scraped title as the denominator (recall) is what stops a short
    board title from winning: 'Data Engineer' covers 2 of the 5 words in
    'Machine Learning Engineer / Data Scientist', so it scores 0.4 and is dropped,
    instead of scoring 1.0 the way a min-length denominator let it.
    """
    a = title_tokens(wanted) - {t for t in title_tokens(company)}
    b = title_tokens(candidate)
    if not a or not b:
        return 0.0
    shared = a & b
    if len(shared) < 2:
        return 0.0  # one generic word in common is not a match
    if (a & ANCHORS) and not (b & ANCHORS):
        return 0.0  # AI/ML job vs a posting with no AI/ML word in it
    score = len(shared) / len(a)
    if a & b & ANCHORS:
        score += 0.05
    return min(score, 1.0)


def best_match(title, board, company=""):
    """Pick the board posting closest to the scraped title. Returns dict or None."""
    best, best_score = None, 0.0
    india_hint = ("india", "bangalore", "bengaluru", "karnataka", "hyderabad",
                  "pune", "chennai", "gurgaon", "noida", "mumbai")
    for posting in board.get("jobs", []):
        score = title_score(title, posting.get("title", ""), company)
        if any(h in (posting.get("location") or "").lower() for h in india_hint):
            score += 0.03
        if score > best_score:
            best, best_score = posting, score
    if best and best_score >= 0.55:
        best = dict(best)
        best["score"] = round(best_score, 2)
        return best
    return None


# ---------------------------------------------------------------------------
# Main resolution
# ---------------------------------------------------------------------------

def find_board(session, company, cache, max_variants=6, delay=0.15):
    """Return the company's public ATS board dict, or None."""
    cache_key = f"company:{re.sub(r'[^a-z0-9]+', '-', (company or '').lower()).strip('-')}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached or None

    variants = slug_variants(company, max_variants)
    found = None
    for provider_name, fetcher in PROVIDERS:
        for slug in variants:
            slug_key = f"{provider_name}:{slug}"
            entry = cache.get(slug_key)
            if entry is not None:
                board = entry or None
            else:
                board = fetcher(session, slug)
                cache.set(slug_key, board or {})
                if delay:
                    time.sleep(delay)
            if board:
                found = board
                break
        if found:
            break
    cache.set(cache_key, found or {})
    return found


def probe_board_page(session, url):
    """Last resort: look for an external apply link inside the board's own page."""
    try:
        r = session.get(url, timeout=20)
    except requests.RequestException:
        return None, "request failed"
    if r.status_code != 200:
        return None, f"http {r.status_code}"
    html = r.text
    for frag, kind in ATS_HOSTS:
        for m in re.finditer(r'https?://[^"\'\\\s<>]+', html):
            if frag in m.group(0):
                return {"ats_type": kind, "apply_url": m.group(0)}, "page"
    if "authenticating" in html[:400].lower():
        return None, "login wall"
    return None, "no external link"


def export_csv(jobs, path):
    cols = ["title", "company", "location", "board", "seniority", "ats_type",
            "fillable", "match_score", "apply_url", "board_url", "posted_at", "url", "note"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for j in jobs:
            w.writerow(j)


def main():
    ap = argparse.ArgumentParser(description="Resolve AI job links to employer ATS forms")
    ap.add_argument("--input", default=INPUT_PATH)
    ap.add_argument("--output", default=OUTPUT_PATH)
    ap.add_argument("--limit", type=int, default=0, help="Only resolve the first N jobs")
    ap.add_argument("--delay", type=float, default=0.15, help="Delay between ATS API calls")
    ap.add_argument("--workers", type=int, default=4, help="Parallel company lookups")
    ap.add_argument("--max-slug-variants", type=int, default=6)
    ap.add_argument("--refresh", action="store_true", help="Ignore the cache")
    ap.add_argument("--probe-boards", action="store_true",
                    help="Also fetch the LinkedIn/Naukri/Indeed page (slow, low yield)")
    ap.add_argument("--fillable-only", action="store_true",
                    help="Keep only rows with a fillable employer form")
    args = ap.parse_args()

    with open(args.input, encoding="utf-8") as f:
        jobs = json.load(f)
    if args.limit:
        jobs = jobs[: args.limit]
    print(f"Resolving {len(jobs)} jobs -> {args.output}")

    cache = Cache(refresh=args.refresh)
    session = make_session()

    # Resolve each distinct company once, in parallel, then map back onto jobs.
    companies = []
    for j in jobs:
        c = j.get("company", "")
        if c and c not in companies:
            companies.append(c)
    print(f"{len(companies)} distinct companies; probing ATS boards "
          f"(workers={args.workers}, variants<={args.max_slug_variants})")

    boards = {}
    if companies:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = {
                pool.submit(find_board, make_session(), c, cache,
                            args.max_slug_variants, args.delay): c
                for c in companies
            }
            done = 0
            for fut in as_completed(futures):
                c = futures[fut]
                try:
                    boards[c] = fut.result()
                except Exception as e:  # never lose the whole run to one company
                    boards[c] = None
                    print(f"  ! {c}: {type(e).__name__}: {e}")
                done += 1
                if done % 25 == 0 or done == len(companies):
                    hits = sum(1 for v in boards.values() if v)
                    print(f"  {done}/{len(companies)} companies, {hits} boards found")

    out = []
    for job in jobs:
        company = job.get("company", "")
        ats_kind, board_kind = classify_url(job.get("url", ""))
        record = dict(job)
        record.update({
            "ats_type": ats_kind, "ats_url": None, "apply_url": None,
            "fillable": False, "resolved_by": None, "match_score": None,
            "board_found": None, "board_url": None, "board_slug": None,
            "candidate_title": None, "board_kind": board_kind, "note": "",
        })
        if ats_kind:
            record.update({
                "ats_url": job["url"],
                "apply_url": apply_url_for(ats_kind, job["url"]),
                "fillable": ats_kind in FILLABLE,
                "resolved_by": "direct",
                "match_score": 1.0,
                "note": f"posting is already on {ats_kind}",
            })
            out.append(record)
            continue

        board = boards.get(company)
        if board:
            record.update({
                "board_found": board["provider"],
                "board_url": board["board_url"],
                "board_slug": board["slug"],
            })
            hit = best_match(job.get("title", ""), board, company)
            if hit:
                kind = board["provider"]
                record.update({
                    "ats_type": kind,
                    "ats_url": hit["url"],
                    "apply_url": hit.get("apply_url") or apply_url_for(kind, hit["url"]),
                    "fillable": kind in FILLABLE,
                    "resolved_by": "board_lookup",
                    "match_score": hit["score"],
                    "candidate_title": hit["title"],
                    "note": f"matched '{hit['title']}' on {kind}/{board['slug']}",
                })
            else:
                record["note"] = (f"board found ({board['provider']}/{board['slug']}, "
                                  f"{len(board.get('jobs', []))} roles) but no title match")
        else:
            record["note"] = f"no public ATS found for '{company}'"

        if not record["ats_url"] and args.probe_boards and board_kind:
            found, why = probe_board_page(session, job.get("url", ""))
            if found:
                record.update({
                    "ats_type": found["ats_type"],
                    "ats_url": found["apply_url"],
                    "apply_url": found["apply_url"],
                    "fillable": found["ats_type"] in FILLABLE,
                    "resolved_by": "board_page",
                    "match_score": 1.0,
                    "note": f"external apply link found on the {board_kind} page",
                })
            else:
                record["note"] += f" | page probe: {why}"
        out.append(record)

    cache.save()

    if args.fillable_only:
        out = [r for r in out if r.get("fillable")]

    out.sort(key=lambda r: (
        0 if r.get("resolved_by") == "direct" else 1 if r.get("fillable") else 2,
        -(r.get("match_score") or 0),
        0 if r.get("is_senior") else 1,
    ))

    payload = {
        "generated_at": _now(),
        "input": args.input,
        "total": len(out),
        "stats": {},
        "jobs": out,
    }
    stats = {}
    for r in out:
        key = r.get("ats_type") or "unresolved"
        stats[key] = stats.get(key, 0) + 1
    payload["stats"] = {
        "by_ats": stats,
        "fillable": sum(1 for r in out if r.get("fillable")),
        "distinct_apply_urls": len({r["apply_url"] for r in out if r.get("apply_url")}),
        "boards_found": sum(1 for b in boards.values() if b),
        "companies_checked": len(companies),
        "resolved_by": {
            k: sum(1 for r in out if r.get("resolved_by") == k)
            for k in ("direct", "board_lookup", "board_page")
        },
    }

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    export_csv(out, CSV_PATH)

    s = payload["stats"]
    print("\n" + "=" * 62)
    print(f"resolved {s['fillable']}/{len(out)} to a fillable employer form "
          f"({s['distinct_apply_urls']} distinct postings)")
    print(f"companies checked {s['companies_checked']}, boards found {s['boards_found']}")
    print("by ats:", ", ".join(f"{k}={v}" for k, v in sorted(stats.items(), key=lambda x: -x[1])))
    print(f"resolved via: direct={s['resolved_by']['direct']} "
          f"board_lookup={s['resolved_by']['board_lookup']} "
          f"board_page={s['resolved_by']['board_page']}")
    print(f"wrote {args.output} and {CSV_PATH}")
    top = [r for r in out if r.get("fillable")][:10]
    if top:
        print("\nTop fillable roles:")
        for r in top:
            print(f"  [{r['ats_type']:15}] {r['title'][:52]:52} {r['company'][:22]:22} "
                  f"score={r.get('match_score')}")
            print(f"                    {r['apply_url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
