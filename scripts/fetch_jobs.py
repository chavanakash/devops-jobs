#!/usr/bin/env python3
"""Fetch DevOps-type jobs (0-2 yrs experience) from free public job APIs.

Writes docs/jobs.json, which the iPhone web app (docs/index.html) reads.
Standard library only, so it runs in GitHub Actions with no installs.
"""
import concurrent.futures as cf
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; DevOpsJobFeed/1.0)"
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "jobs.json")
MAX_AGE_DAYS = 30
MAX_YEARS = 2

# ---------- what counts as a relevant job ----------
TITLE_INCLUDE = re.compile(
    r"devops|dev ops|devsecops|mlops|site reliability|\bsre\b|platform engineer|"
    r"cloud engineer|cloud operations|cloud ops|infrastructure engineer|infra engineer|"
    r"build (and|&) release|release engineer|kubernetes|ci/?cd|automation engineer|"
    r"production engineer|systems? engineer.*(cloud|linux)|cloud.*(support|associate)",
    re.I,
)
TITLE_EXCLUDE = re.compile(
    r"\b(senior|sr\.?|lead|principal|staff|manager|director|head|vp|vice president|"
    r"architect|chief|expert|specialist ii|iii|iv|intern|internship|sales|account executive|"
    r"recruit|marketing|leader|design release|hardware|electrical)\b",
    re.I,
)
JUNIOR_HINT = re.compile(r"\b(junior|jr\.?|associate|entry|graduate|fresher|trainee|engineer i|level 1|l1|new grad)\b", re.I)

# Skills from the resume -> used for the match score.
SKILLS = {
    "AWS": r"\baws\b|amazon web services",
    "Azure": r"\bazure\b",
    "Kubernetes": r"kubernetes|\bk8s\b",
    "Docker": r"docker|container",
    "Terraform": r"terraform",
    "Jenkins": r"jenkins",
    "ArgoCD": r"argo ?cd|gitops",
    "Helm": r"\bhelm\b",
    "Prometheus": r"prometheus",
    "Grafana": r"grafana",
    "CI/CD": r"ci/?cd|continuous (integration|delivery|deployment)|pipelines?",
    "EKS/AKS": r"\beks\b|\baks\b",
    "Linux": r"linux",
    "Python": r"python",
    "Bash": r"\bbash\b|shell script",
    "Trivy/SonarQube": r"trivy|sonarqube|devsecops",
    "Git": r"\bgit\b|github|gitlab",
}
SKILL_RX = {k: re.compile(v, re.I) for k, v in SKILLS.items()}

INDIA = re.compile(
    r"india|bengaluru|bangalore|pune|hyderabad|mumbai|gurgaon|gurugram|noida|chennai|"
    r"delhi|kolkata|ahmedabad|kochi|jaipur|coimbatore|thiruvananthapuram|indore|chandigarh",
    re.I,
)
GLOBAL = re.compile(r"anywhere|worldwide|global|\bapac\b|\basia\b|emea.*asia", re.I)
EN_WORDS = re.compile(r"\b(the|and|with|you|will|our|experience|team|of|to)\b", re.I)
FOREIGN_WORDS = re.compile(r"\b(und|der|die|mit|wir|für|sie|el|los|las|con|para|nous|vous|avec|les|des|une)\b", re.I)


def is_english(text):
    en, fo = len(EN_WORDS.findall(text[:3000])), len(FOREIGN_WORDS.findall(text[:3000]))
    return en >= 8 and en > 2 * fo

# Experience phrases like "3+ years", "2-4 years", "minimum of 5 years", "1 to 3 yrs"
NUM = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"
EXP_RX = re.compile(
    NUM + r"\s*\+?\s*(?:(?:-|–|—|to)\s*" + NUM + r"\s*\+?\s*)?(?:years?|yrs?)", re.I
)
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
         "eight": 8, "nine": 9, "ten": 10}


def num(s):
    s = s.lower()
    return WORDS.get(s) if s in WORDS else int(s)


def strip_html(s):
    s = html.unescape(s or "")
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</li>|</div>|</h\d>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def required_years(text):
    """Return the minimum years of experience the posting demands, or None if not stated.

    Only counts numbers near the word 'experience' (to skip '10 years old company').
    Postings often list several (e.g. '3+ yrs overall, 1+ yr Terraform'); the overall
    bar is the largest lower bound, so that's what we return.
    """
    best = None
    for m in EXP_RX.finditer(text):
        ctx = text[max(0, m.start() - 80): m.end() + 80].lower()
        if not re.search(r"experien|exp\b|background|industry|professional|working", ctx):
            continue
        if re.search(r"(company|founded|history|anniversary|old|warranty|in business)", ctx[60:140]):
            continue
        lo = num(m.group(1))
        if lo is None or lo > 20:
            continue
        best = lo if best is None else max(best, lo)
    return best


def get(url, timeout=40, tries=3):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def iso(d):
    if d is None or d == "":
        return None
    try:
        if isinstance(d, (int, float)):
            if d > 1e12:
                d /= 1000
            return dt.datetime.fromtimestamp(d, dt.timezone.utc).isoformat()
        s = str(d).replace("Z", "+00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", s):
            s = s.replace(" ", "T") + "+00:00"
        t = dt.datetime.fromisoformat(s)
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        return t.isoformat()
    except Exception:
        return None


def job(source, title, company, location, url, posted, desc_html, salary=None):
    return {
        "source": source, "title": (title or "").strip(), "company": (company or "").strip(),
        "location": (location or "").strip() or "Not specified", "url": url,
        "posted": iso(posted), "_desc": strip_html(desc_html), "salary": salary,
    }


# ---------- sources ----------
def src_remotive():
    d = get("https://remotive.com/api/remote-jobs?category=devops")
    return [job("Remotive", j["title"], j["company_name"], j.get("candidate_required_location") or "Remote",
                j["url"], j.get("publication_date"), j.get("description"), j.get("salary") or None)
            for j in d.get("jobs", [])]


def src_remoteok():
    d = get("https://remoteok.com/api?tag=devops")
    out = []
    for j in d:
        if not isinstance(j, dict) or "position" not in j:
            continue
        sal = None
        if j.get("salary_min"):
            sal = f"${j['salary_min']:,}–${j.get('salary_max') or j['salary_min']:,}"
        out.append(job("RemoteOK", j["position"], j.get("company"), j.get("location") or "Remote",
                       j.get("apply_url") or j.get("url"), j.get("date"), j.get("description"), sal))
    return out


def src_jobicy():
    d = get("https://jobicy.com/api/v2/remote-jobs?count=100&tag=devops")
    return [job("Jobicy", j["jobTitle"], j.get("companyName"), "Remote – " + (j.get("jobGeo") or "Anywhere"),
                j["url"], j.get("pubDate"), j.get("jobDescription")) for j in d.get("jobs", [])]


def src_arbeitnow():
    out = []
    for p in (1, 2, 3, 4):
        d = get(f"https://www.arbeitnow.com/api/job-board-api?page={p}")
        for j in d.get("data", []):
            loc = j.get("location") or ""
            if j.get("remote"):
                loc = (loc + " (Remote)").strip()
            out.append(job("Arbeitnow", j["title"], j.get("company_name"), loc, j["url"],
                           j.get("created_at"), j.get("description")))
    return out


HIMALAYAS_QUERIES = ("devops", "site reliability", "cloud engineer", "platform engineer", "sre")


def src_himalayas(q):
    out = []
    if True:
        for p in (1, 2, 3):
            d = get(f"https://himalayas.app/jobs/api/search?q={urllib.parse.quote(q)}&page={p}")
            for j in d.get("jobs", []):
                loc = ", ".join(j.get("locationRestrictions") or []) or "Worldwide"
                out.append(job("Himalayas", j["title"], j.get("companyName"), "Remote – " + loc,
                               j.get("applicationLink") or j.get("guid"), j.get("pubDate"),
                               j.get("description")))
    return out


GREENHOUSE = ["groww", "druva", "gitlab", "datadog", "cloudflare", "mongodb", "elastic", "databricks",
              "twilio", "okta", "zscaler", "rubrik", "hackerrank", "stripe", "coinbase", "airbnb",
              "dropbox", "figma", "grafanalabs", "canonical", "toast", "sumologic", "newrelic", "pagerduty"]
LEVER = ["cred", "zeta", "paytm", "meesho", "spotify", "mindtickle"]
ASHBY = ["sarvam", "notion", "linear", "supabase", "ramp"]


def src_greenhouse(board):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true", timeout=40)
    name = board.capitalize()
    out = []
    for j in d.get("jobs", []):
        if not TITLE_INCLUDE.search(j.get("title", "")):
            continue  # skip early: these boards are big
        out.append(job("Careers page", j["title"], j.get("company_name") or name,
                       (j.get("location") or {}).get("name"), j["absolute_url"],
                       j.get("first_published") or j.get("updated_at"), j.get("content")))
    return out


def src_lever(company):
    d = get(f"https://api.lever.co/v0/postings/{company}?mode=json")
    out = []
    for j in d:
        if not TITLE_INCLUDE.search(j.get("text", "")):
            continue
        desc = (j.get("description") or "") + " ".join(
            (l.get("text", "") + " " + l.get("content", "")) for l in j.get("lists", [])) + (j.get("additional") or "")
        out.append(job("Careers page", j["text"], company.capitalize(),
                       (j.get("categories") or {}).get("location"),
                       j.get("applyUrl") or j.get("hostedUrl"), j.get("createdAt"), desc))
    return out


def src_ashby(board):
    d = get(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
    out = []
    for j in d.get("jobs", []):
        if not TITLE_INCLUDE.search(j.get("title", "")):
            continue
        loc = j.get("location") or ""
        if j.get("isRemote"):
            loc += " (Remote)"
        out.append(job("Careers page", j["title"], board.capitalize(), loc,
                       j.get("applyUrl") or j.get("jobUrl"), j.get("publishedAt"),
                       j.get("descriptionHtml") or j.get("descriptionPlain")))
    return out


ADZUNA_COUNTRIES = ["in", "gb", "de", "nl", "sg", "ae", "ca", "au", "ie"]


def src_adzuna(country):
    app_id, key = os.environ.get("ADZUNA_APP_ID"), os.environ.get("ADZUNA_APP_KEY")
    out = []
    for q in ("devops", "site reliability engineer", "cloud engineer", "platform engineer"):
        pages = (1, 2, 3) if country == "in" else (1,)
        for p in pages:
            url = (f"https://api.adzuna.com/v1/api/jobs/{country}/search/{p}?app_id={app_id}&app_key={key}"
                   f"&results_per_page=50&max_days_old={MAX_AGE_DAYS}&sort_by=date"
                   f"&what={urllib.parse.quote(q)}&content-type=application/json")
            for j in get(url).get("results", []):
                sal = None
                if j.get("salary_min") and country == "in":
                    sal = f"₹{j['salary_min']/1e5:.1f}–{(j.get('salary_max') or j['salary_min'])/1e5:.1f} LPA"
                out.append(job("Adzuna", strip_html(j.get("title")), (j.get("company") or {}).get("display_name"),
                               (j.get("location") or {}).get("display_name"), j.get("redirect_url"),
                               j.get("created"), j.get("description"), sal))
    return out


def all_sources():
    tasks = {"Remotive": src_remotive, "RemoteOK": src_remoteok, "Jobicy": src_jobicy,
             "Arbeitnow": src_arbeitnow}
    for q in HIMALAYAS_QUERIES:
        tasks[f"himalayas:{q}"] = (lambda q=q: src_himalayas(q))
    if os.environ.get("ADZUNA_APP_ID") and os.environ.get("ADZUNA_APP_KEY"):
        for c in ADZUNA_COUNTRIES:
            tasks[f"adzuna:{c}"] = (lambda c=c: src_adzuna(c))
    for b in GREENHOUSE:
        tasks[f"greenhouse:{b}"] = (lambda b=b: src_greenhouse(b))
    for c in LEVER:
        tasks[f"lever:{c}"] = (lambda c=c: src_lever(c))
    for b in ASHBY:
        tasks[f"ashby:{b}"] = (lambda b=b: src_ashby(b))
    jobs, status = [], {}
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(fn): name for name, fn in tasks.items()}
        for f in cf.as_completed(futs):
            name = futs[f]
            try:
                res = f.result()
                jobs.extend(res)
                status[name] = len(res)
            except Exception as e:  # one broken source must not kill the run
                status[name] = f"error: {type(e).__name__}"
                print(f"[warn] {name}: {e}", file=sys.stderr)
    return jobs, status


# ---------- filter + score ----------
def region(loc, desc):
    if INDIA.search(loc):
        return "India"
    if GLOBAL.search(loc):
        # remote jobs open worldwide / APAC are reachable from India
        return "Remote"
    return "Abroad"  # includes "Remote – <specific country>"


def process(raw):
    now = dt.datetime.now(dt.timezone.utc)
    seen, out = set(), []
    for j in raw:
        t = j["title"]
        if not t or not j["url"] or not TITLE_INCLUDE.search(t) or TITLE_EXCLUDE.search(t):
            continue
        if j["posted"]:
            age = (now - dt.datetime.fromisoformat(j["posted"])).days
            if age > MAX_AGE_DAYS:
                continue
        desc = j.pop("_desc")
        if not is_english(desc):
            continue
        yrs = required_years(desc)
        if yrs is not None and yrs > MAX_YEARS:
            continue
        key = (re.sub(r"\W+", "", j["company"].lower()), re.sub(r"\W+", "", t.lower()), j["location"].lower()[:20])
        if key in seen:
            continue
        seen.add(key)
        matched = [k for k, rx in SKILL_RX.items() if rx.search(desc) or rx.search(t)]
        score = round(100 * len(matched) / 9)  # ~9 skills matched = a near-perfect DevOps fit
        if JUNIOR_HINT.search(t):
            score += 10
        if yrs is not None:
            score += 5  # explicitly within range beats unknown
        j.update({
            "id": f"{abs(hash(key)) % 10**10}",
            "region": region(j["location"], desc),
            "years": yrs,
            "skills": matched,
            "score": min(score, 100),
            "junior": bool(JUNIOR_HINT.search(t)),
            "summary": desc[:600],
        })
        if j["score"] < 20:
            continue  # barely mentions any of your skills
        out.append(j)
    out.sort(key=lambda x: (x["score"], x["posted"] or ""), reverse=True)
    return out


def main():
    raw, status = all_sources()
    jobs = process(raw)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump({"updated": dt.datetime.now(dt.timezone.utc).isoformat(), "count": len(jobs),
                   "sources": status, "jobs": jobs}, f, ensure_ascii=False, separators=(",", ":"))
    by = {}
    for j in jobs:
        by[j["region"]] = by.get(j["region"], 0) + 1
    print(f"raw={len(raw)} kept={len(jobs)} by_region={by}")
    print("sources:", json.dumps(status, sort_keys=True))


if __name__ == "__main__":
    main()
