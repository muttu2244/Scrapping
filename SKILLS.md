# SKILLS.md — Daily AI/ML job shortlist → employer-side application

A repeatable pipeline that finds fresh (≤24h) senior AI/ML roles in Bangalore,
narrows them to a fillable shortlist, and gets you to the employer's own
application form — where **you** press Submit.

Last verified run: **2026-12-04** (numbers below are from that run).

> **The one rule.** Automate the *employer* side, never the job board.
> Everything here runs with no login, so there is no board account to restrict.
> The realistic failure mode is an IP rate-limit (429), which the cache absorbs.
> Never add logged-in LinkedIn/Naukri/Indeed automation to this pipeline.

---

## Pipeline

```
job_scraper.py --apify          ->  jobs_last24h.json      (all boards, ≤24h)
AI title filter                 ->  ai_jobs_last24h.json   (AI roles, senior first)
resolve_ats.py                  ->  ats_jobs.json / .csv   (employer forms)
you, in a browser               ->  fill the form, press Submit
```

---

## Step 0 — Prerequisites (once)

| Need | Check |
|---|---|
| Python 3.12 | `python -V` |
| `requests`, `lxml` | `python -c "import requests, lxml"` |
| Apify token in `.env` | `APIFY_TOKEN=apify_api_...` (never commit `.env`) |
| Skill files present | `job_scraper.py`, `resolve_ats.py` |

`.env` also holds optional knobs:

```
APIFY_MAX_RESULTS=100
APIFY_EXPERIENCE=              # leave EMPTY for 24h AI/ML (15+ returns ~0 on Naukri)
APIFY_NAUKRI_POSTED_WITHIN=24 hours
```

---

## Step 1 — Scrape the last 24 hours

```bash
python -u job_scraper.py --apify --apify-max 100 \
  --skip-linkedin --skip-naukri --skip-ats --skip-adzuna --skip-jooble \
  --queries "AI Engineer" "Machine Learning Engineer" "MLOps Engineer" "AI Architect" "AI Tech Manager"
```

- 5 queries × 3 boards, capped at 100 rows each.
- **Takes 5–8 minutes.** Run it in the background and poll for the exit marker; a
  foreground shell will time out.
  ```bash
  (python -u job_scraper.py --apify --apify-max 100 --skip-linkedin --skip-naukri \
     --skip-ats --skip-adzuna --skip-jooble \
     --queries "AI Engineer" "Machine Learning Engineer" "MLOps Engineer" \
               "AI Architect" "AI Tech Manager" > run.log 2>&1; echo "EXIT:$?" >> run.log)
  ```
- Expected (2026-12-04): **655 raw → 484 unique** (linkedin 250 / indeed 175 / naukri 59),
  cost ≈ **$0.15** of the Apify $5 monthly credit.
- Writes `jobs_last24h.json`, `jobs_last24h.csv`, and upserts `jobs.db`.
- No network? Rebuild from the database for free: `python job_scraper.py --from-db`
  (this re-exports the DB; it does not re-apply the 24h window, so use it for
  analysis, not for a fresh shortlist).

## Step 2 — Keep only AI roles, senior first

```bash
python - <<'EOF'
import json, re
AI  = re.compile(r"\b(ai|a\.i\.|artificial intelligence|machine learning|ml|mlops|deep learning|nlp|llm|genai|generative|data scien|computer vision|neural|prompt)\b", re.I)
SR  = re.compile(r"architect|principal|\bhead\b|director|\bvp\b|vice president|chief|staff|\blead\b|manager", re.I)
MID = re.compile(r"senior|sr\.?|specialist|consultant", re.I)
jobs = json.load(open("jobs_last24h.json", encoding="utf-8"))
out = []
for j in jobs:
    t = j.get("title", "")
    if not AI.search(t):
        continue
    j = dict(j)
    j["seniority"] = "senior" if SR.search(t) else "mid-senior" if MID.search(t) else "unspecified"
    j["is_senior"] = j["seniority"] == "senior"
    out.append(j)
out.sort(key=lambda r: (not r["is_senior"], r["seniority"] != "mid-senior"))
json.dump(out, open("ai_jobs_last24h.json", "w", encoding="utf-8"), indent=2, ensure_ascii=False)
from collections import Counter
print(len(jobs), "->", len(out), Counter(j["board"] for j in out), Counter(j["seniority"] for j in out))
EOF
```

- Expected: **484 → 261** (linkedin 166 / naukri 59 / indeed 36;
  senior 97 / mid-senior 50 / unspecified 114).
- Sorting puts `architect|principal|head|director|vp|chief|staff|lead|manager` first —
  the titles you actually want at 20+ years.
- **Known gaps in the regex:** it misses titles like `Agentic Systems Engineer`,
  `Forward Deployed Engineer`, `AIML`. Add words to `AI` if you want them.

## Step 3 — Resolve each link to the employer's application form

```bash
python -u resolve_ats.py                 # ~6–8 min first run, instant on cache
```

Useful flags:

```bash
python resolve_ats.py --limit 10         # smoke test, no cache writes worth keeping
python resolve_ats.py --fillable-only    # only rows with a real form
python resolve_ats.py --workers 6        # parallel company lookups (default 4)
python resolve_ats.py --refresh          # ignore .ats_cache.json (7-day TTL)
python resolve_ats.py --probe-boards     # also fetch the board page: slow, near-zero yield
```

**How it resolves** (no login, no keys, no browser):

1. **Direct** — the URL is already an ATS host → classify it.
2. **Board lookup** — guess the company's public ATS slug and read the board's public
   JSON API, then title-match the posting:

   | ATS | Endpoint |
   |---|---|
   | Greenhouse | `boards-api.greenhouse.io/v1/boards/{slug}/jobs` |
   | Lever | `api.lever.co/v0/postings/{slug}?mode=json` |
   | Ashby | `api.ashbyhq.com/posting-api/job-board/{slug}` |
   | SmartRecruiters | `api.smartrecruiters.com/v1/companies/{slug}/postings` |

3. **Board page** (`--probe-boards` only) — look for an external apply link in the
   LinkedIn/Naukri/Indeed page.

**Expected yield (2026-12-04):** 199 companies → **24 boards found** → **10 rows on a
fillable form (8 distinct postings)**, all verified HTTP 200. Every one of the 261 links
is a board page, so `direct = 0`; everything useful comes from `board_lookup`.

Resolved examples: Sigmoid (Greenhouse), Valtech (Greenhouse), Capco (Greenhouse),
Smartsheet (Greenhouse), HP (Greenhouse), Avathon (Greenhouse embed), Egis Group
(SmartRecruiters), OpenAI (Ashby).

**Why the other ~250 stay unresolved** — this is the honest ceiling, not a bug:

- Indian mid-size firms (TheMathCompany, Tredence, Kanini, Fractal, Mu Sigma) post on
  Naukri only; no public Greenhouse/Lever/Ashby board to read.
- Large enterprises (Infosys, EY, Accenture, PwC, Google, Cisco, SAP, Visa, HSBC, Optum)
  use Workday / SuccessFactors / custom portals. Workday needs a per-tenant host and
  site name, so it is not slug-guessable.
- A board can be found while the specific role has been renamed or closed — those rows
  carry `board_url` plus a "no title match" note. Open the board and look.

**Matching rule** (in `title_score`): the scraped title is the denominator, so a short
board title cannot win. `Data Engineer` covers 2 of the 5 words in
`Machine Learning Engineer / Data Scientist` → 0.40, rejected. Threshold 0.55, at least
2 shared words, and at least one AI/ML word must appear on both sides.

## Step 4 — Apply (assisted, human submits)

```bash
python -c "
import json
d=json.load(open('ats_jobs.json',encoding='utf-8'))
for j in [x for x in d['jobs'] if x['fillable']]:
    print(j['ats_type'],'|',j['seniority'],'|',j['title'],'@',j['company'])
    print('   ',j['apply_url'])
"
```

Per job, 5–10 minutes:

1. Open `apply_url` — it is the employer's form, so you are a normal candidate.
2. Paste from your resume profile (name, email, phone, LinkedIn, current company,
   notice period, expected CTC).
3. **Upload the resume manually.** No browser lets a script set a file input.
4. Answer custom questions yourself — sponsorship, relocation, salary, "why us".
5. Read it once, then **you** press Submit.

Workday-specific: it needs an account per company, an emailed verification code, and
may show an Arkose CAPTCHA. That is friction, not a penalty — it is the reason Workday
stays a manual, best-effort path.

**Pace it.** A handful of well-targeted senior applications a day. Mass-blasting dozens
of forms in an hour looks like a bot to every ATS vendor and will get you filtered.

## Step 5 — Verify before trusting a run

```bash
python -c "
import json; d=json.load(open('ats_jobs.json',encoding='utf-8'))
print(d['stats']); print('rows', d['total'])
fill=[j for j in d['jobs'] if j['fillable']]
print('fillable', len(fill), 'distinct', len({j['apply_url'] for j in fill}), 'senior', sum(j['is_senior'] for j in fill))
"
```

Sanity checks: `total` equals the Step 2 count, `distinct_apply_urls` > 0, and spot-open
two `apply_url`s in a browser. A cached slug can go stale (a company switches ATS), so
`--refresh` weekly.

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `APIFY_TOKEN not set`, exits 0 | `.env` missing/empty | add `APIFY_TOKEN=` to `.env` |
| 401 from Apify | bad token | re-copy from Apify → Settings → API |
| 402 from Apify | free credit spent | wait for monthly reset or lower `--apify-max` |
| 0 Naukri rows | `APIFY_EXPERIENCE` set to `15+` | set it empty |
| 0 rows at all | boards returned nothing new | rerun later; the file is overwritten each run |
| `429` from LinkedIn | IP rate limit | not an account issue; use `--apify`, never log in |
| `boards found` but `fillable` 0 | only renamed/closed roles matched | open `board_url` for that company |
| Wrong company matched | slug collision (`quantum` → `Quantum Ai Systems`) | raise threshold, or delete that `.ats_cache.json` entry |
| Run seems hung | 200 companies × up to 24 requests | run in background, poll `run.log` for `EXIT:` |

---

## Data contract

`ats_jobs.json`

```jsonc
{
  "generated_at": "2026-12-04T...Z",
  "input": "ai_jobs_last24h.json",
  "total": 261,
  "stats": { "by_ats": {...}, "fillable": 10, "distinct_apply_urls": 8,
             "boards_found": 24, "companies_checked": 199,
             "resolved_by": {"direct": 0, "board_lookup": 10, "board_page": 0} },
  "jobs": [{
    "title", "company", "location", "url", "posted_at", "board", "seniority", "is_senior",
    "ats_type":    "greenhouse | lever | ashby | smartrecruiters | workday | null",
    "ats_url":     "employer job posting",
    "apply_url":   "form to open",
    "fillable":    true,
    "resolved_by": "direct | board_lookup | board_page",
    "match_score": 1.03,
    "candidate_title": "title on the employer board",
    "board_found", "board_url", "board_slug",
    "note": "why it resolved or didn't"
  }]
}
```

`ats_jobs.csv` — the same rows in spreadsheet column order (`--fillable-only` respected).

---

## Daily cadence

```bash
# 1  scrape (background, 5–8 min)
(python -u job_scraper.py --apify --apify-max 100 --skip-linkedin --skip-naukri \
   --skip-ats --skip-adzuna --skip-jooble \
   --queries "AI Engineer" "Machine Learning Engineer" "MLOps Engineer" \
             "AI Architect" "AI Tech Manager" > run.log 2>&1; echo "EXIT:$?" >> run.log)
# 2  wait for EXIT:0 in run.log, then the Step 2 heredoc
# 3  python -u resolve_ats.py --fillable-only
# 4  apply to the top 2–3 by eye; press Submit yourself
```

Morning is best: the India boards refresh overnight, so a 24h window at 09:00 catches
yesterday's postings before recruiters are buried in applications.

---

## Deliberately not in this skill

- Logging in to LinkedIn / Naukri / Indeed, or automating Easy Apply — the ban vector.
- Auto-submitting any form, or auto-uploading the resume (browsers block it).
- Inventing answers to screening questions.
- Bulk applying. Volume is what turns assistance into spam.

## Not built yet (next steps, if wanted)

- `profile.json` — the resume fields, so the form filling is copy-paste instead of typing
  (needs notice period, expected CTC, work authorization, relocation preference).
- A Tampermonkey userscript that fills Greenhouse / Lever / Ashby forms from
  `profile.json`, leaving Submit to you.
