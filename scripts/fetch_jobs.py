#!/usr/bin/env python3
"""Fetch DevOps-type jobs (0-2 yrs experience) from free public job APIs.

Writes docs/jobs.json, which the iPhone web app (docs/index.html) reads.
Standard library only, so it runs in GitHub Actions with no installs.
"""
import concurrent.futures as cf
import hashlib
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (compatible; DevOpsJobFeed/1.0)"
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "jobs.json")
MAX_AGE_DAYS = 14   # only fresh postings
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


def job(source, title, company, location, url, posted, desc_html, salary=None, startup=False, skills_text=None):
    return {"startup": startup, "_skills_text": skills_text,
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


# Indian startups / product companies (verified to have public job feeds)
IN_GREENHOUSE = ["groww", "druva", "slice", "inmobi", "glance", "observeai", "sigmoid", "truecaller", "clear", "porter"]
IN_LEVER = ["cred", "zeta", "paytm", "meesho", "mindtickle", "fi", "porter", "pocketfm", "fampay", "hevodata"]
IN_ASHBY = ["sarvam", "scaler", "signoz", "bureau", "navi", "spotdraft", "atlan", "leap", "headout"]
IN_SMARTRECRUITERS = ["swiggy", "freshworks", "unacademy", "ixigo", "shipsy", "upstox", "cars24", "whatfix",
                      "lendingkart", "interviewbit", "mindtickle"]
NAMES = {"fi": "Fi Money", "hevodata": "Hevo Data", "pocketfm": "Pocket FM", "fampay": "FamPay", "signoz": "SigNoz",
         "spotdraft": "SpotDraft", "observeai": "Observe.AI", "inmobi": "InMobi", "clear": "Clear (ClearTax)",
         "cars24": "CARS24", "interviewbit": "InterviewBit", "leap": "Leap", "sarvam": "Sarvam AI"}
STARTUPS = set(IN_GREENHOUSE + IN_LEVER + IN_ASHBY + IN_SMARTRECRUITERS)


def cname(slug):
    return NAMES.get(slug, slug.capitalize())


GLOBAL_GREENHOUSE = ["gitlab", "gitlab", "datadog", "cloudflare", "mongodb", "elastic", "databricks",
              "twilio", "okta", "zscaler", "rubrik", "hackerrank", "stripe", "coinbase", "airbnb",
              "dropbox", "figma", "grafanalabs", "canonical", "toast", "sumologic", "newrelic", "pagerduty"]
GREENHOUSE = IN_GREENHOUSE + [b for b in GLOBAL_GREENHOUSE if b not in IN_GREENHOUSE]
LEVER = IN_LEVER + ["spotify"]
ASHBY = IN_ASHBY + ["notion", "linear", "supabase", "ramp"]


def src_greenhouse(board):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true", timeout=40)
    name = cname(board)
    out = []
    for j in d.get("jobs", []):
        if not TITLE_INCLUDE.search(j.get("title", "")):
            continue  # skip early: these boards are big
        out.append(job("Careers page", j["title"], j.get("company_name") or name,
                       (j.get("location") or {}).get("name"), j["absolute_url"],
                       j.get("first_published") or j.get("updated_at"), j.get("content"), startup=board in STARTUPS))
    return out


def src_lever(company):
    d = get(f"https://api.lever.co/v0/postings/{company}?mode=json")
    out = []
    for j in d:
        if not TITLE_INCLUDE.search(j.get("text", "")):
            continue
        desc = (j.get("description") or "") + " ".join(
            (l.get("text", "") + " " + l.get("content", "")) for l in j.get("lists", [])) + (j.get("additional") or "")
        out.append(job("Careers page", j["text"], cname(company),
                       (j.get("categories") or {}).get("location"),
                       j.get("applyUrl") or j.get("hostedUrl"), j.get("createdAt"), desc,
                       startup=company in STARTUPS))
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
        out.append(job("Careers page", j["title"], cname(board), loc,
                       j.get("applyUrl") or j.get("jobUrl"), j.get("publishedAt"),
                       j.get("descriptionHtml") or j.get("descriptionPlain"), startup=board in STARTUPS))
    return out


def src_smartrecruiters(company):
    d = get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100")
    out = []
    for j in d.get("content", []):
        if not TITLE_INCLUDE.search(j.get("name", "")) or TITLE_EXCLUDE.search(j.get("name", "")):
            continue
        det = get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{j['id']}")
        secs = (det.get("jobAd") or {}).get("sections") or {}
        desc = " ".join((v or {}).get("text", "") for v in secs.values())
        loc = j.get("location") or {}
        loc = ", ".join(x for x in (loc.get("city"), loc.get("country", "").upper()) if x)
        if (j.get("location") or {}).get("country", "").lower() == "in":
            loc = loc.replace("IN", "India")
        out.append(job("Careers page", j["name"], (j.get("company") or {}).get("name") or cname(company), loc,
                       det.get("applyUrl") or f"https://jobs.smartrecruiters.com/{company}/{j['id']}",
                       j.get("releasedDate"), desc, startup=True))
    return out


# ---------- LinkedIn (public guest job search, no login) ----------
LI_HDR = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}
LI_SEARCHES = (
    [("India", q, 2) for q in ("devops engineer", "site reliability engineer", "cloud engineer", "platform engineer")]
    + [(loc, "devops engineer", 1) for loc in ("United Arab Emirates", "Singapore", "Germany")]
)
LI_MAX_DETAILS = 40


class RateLimited(Exception):
    pass


def get_text(url, headers, timeout=20):
    """One short retry on 429, then give up with RateLimited so the caller stops hitting the site."""
    req = urllib.request.Request(url, headers=headers)
    for i in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            if i == 1:
                raise RateLimited()
            time.sleep(10)


def src_linkedin():
    """Past-7-days, Entry level + Associate, newest first. Polite: sequential with pauses."""
    cards = {}
    for loc, q, pages in LI_SEARCHES:
        for p in range(pages):
            url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?"
                   + urllib.parse.urlencode({"keywords": q, "location": loc, "f_TPR": "r604800",
                                             "f_E": "2,3", "sortBy": "DD", "start": p * 10}))
            try:
                html_ = get_text(url, LI_HDR)
            except RateLimited:
                print("[warn] linkedin rate-limited: stopping LinkedIn search for this run", file=sys.stderr)
                return linkedin_jobs(cards, details=False)
            except Exception as e:
                print(f"[warn] linkedin {loc}/{q}/{p}: {e}", file=sys.stderr)
                continue
            found = 0
            for c in html_.split("<li>")[1:]:
                m = re.search(r"jobPosting:(\d+)", c)
                t = re.search(r'base-search-card__title">\s*(.*?)\s*</h3>', c, re.S)
                if not (m and t):
                    continue
                found += 1
                co = re.search(r'base-search-card__subtitle">.*?>\s*(.*?)\s*</a>', c, re.S)
                lo = re.search(r'job-search-card__location">\s*(.*?)\s*</span>', c, re.S)
                da = re.search(r'datetime="([\d-]+)"', c)
                cards[m.group(1)] = {"title": html.unescape(t.group(1)), "company": html.unescape(co.group(1)) if co else "",
                                     "location": html.unescape(lo.group(1)) if lo else loc, "date": da.group(1) if da else None}
            time.sleep(2.5)
            if found < 10:
                break
    return linkedin_jobs(cards, details=True)


def linkedin_jobs(cards, details):
    """Fetch descriptions (for experience + skill matching) for relevant titles, until rate-limited."""
    out, fetched = [], 0
    for jid, c in cards.items():
        if not TITLE_INCLUDE.search(c["title"]) or TITLE_EXCLUDE.search(c["title"]):
            continue
        desc = ""
        if details and fetched < LI_MAX_DETAILS:
            fetched += 1
            try:
                page = get_text(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{jid}", LI_HDR)
                m = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', page, re.S)
                desc = m.group(1) if m else ""
                time.sleep(2)
            except RateLimited:
                details = False  # stop detail requests; keep the rest with title-only info
            except Exception:
                pass
        out.append(job("LinkedIn", c["title"], c["company"], c["location"],
                       f"https://www.linkedin.com/jobs/view/{jid}", c["date"], desc,
                       skills_text=None if desc else c["title"]))
    return out


# ---------- Instahyre (Indian startup-heavy job site, public search API) ----------
def src_instahyre():
    out = []
    for skill in ("devops", "kubernetes", "terraform", "site reliability", "aws"):
        for off in (0, 35, 70):
            url = ("https://www.instahyre.com/api/v1/job_search?"
                   + urllib.parse.urlencode({"skills": skill, "years": 1, "limit": 35, "offset": off}))
            d = get(url)
            for j in d.get("objects", []):
                e = j.get("employer") or {}
                small = (e.get("employee_count") or 10**6) <= 1000 or (e.get("company_founded") or 0) >= 2012
                kw = " ".join(j.get("keywords") or [])
                out.append(job("Instahyre", j.get("title"), e.get("company_name"), (j.get("locations") or "India"),
                               j.get("public_url"), None,
                               (e.get("instahyre_note") or "") + " Skills: " + kw,
                               startup=small, skills_text=kw + " " + (j.get("title") or "")))
            if not d.get("meta", {}).get("next"):
                break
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
    for c in IN_SMARTRECRUITERS:
        tasks[f"smartrecruiters:{c}"] = (lambda c=c: src_smartrecruiters(c))
    tasks["LinkedIn"] = src_linkedin
    tasks["Instahyre"] = src_instahyre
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


def load_first_seen():
    """id -> first time we saw the job, kept across runs so 'NEW' badges and undated jobs work."""
    try:
        with open(OUT) as f:
            return {j["id"]: j.get("first_seen") for j in json.load(f).get("jobs", []) if j.get("first_seen")}
    except Exception:
        return {}


def process(raw):
    now = dt.datetime.now(dt.timezone.utc)
    first_seen = load_first_seen()
    seen, out = set(), []
    for j in raw:
        t = j["title"]
        if not t or not j["url"] or not TITLE_INCLUDE.search(t) or TITLE_EXCLUDE.search(t):
            continue
        key = (re.sub(r"\W+", "", j["company"].lower()), re.sub(r"\W+", "", t.lower()), j["location"].lower()[:20])
        jid = hashlib.md5("|".join(key).encode()).hexdigest()[:12]
        j["first_seen"] = first_seen.get(jid) or now.isoformat()
        j["dated"] = bool(j["posted"])
        if not j["posted"]:
            j["posted"] = j["first_seen"]  # undated sources (Instahyre): use when we first saw it
        if (now - dt.datetime.fromisoformat(j["posted"])).days > MAX_AGE_DAYS:
            continue
        desc = j.pop("_desc")
        skills_text = j.pop("_skills_text")
        if desc and len(desc) > 300 and not is_english(desc):
            continue
        yrs = required_years(desc)
        if yrs is not None and yrs > MAX_YEARS:
            continue
        if key in seen:
            continue
        seen.add(key)
        text = (skills_text or desc) + " " + t
        matched = [k for k, rx in SKILL_RX.items() if rx.search(text)]
        score = round(100 * len(matched) / 9)  # ~9 skills matched = a near-perfect DevOps fit
        if skills_text and not desc.strip():
            score = max(score, 50)  # no description available: neutral score, title already matched
        if JUNIOR_HINT.search(t):
            score += 10
        if yrs is not None:
            score += 5  # explicitly within range beats unknown
        j.update({
            "id": jid,
            "region": region(j["location"], desc),
            "years": yrs,
            "skills": matched,
            "score": min(score, 100),
            "junior": bool(JUNIOR_HINT.search(t)),
            "summary": desc[:600] or "Open the posting for the full description.",
        })
        if j["score"] < 20:
            continue  # barely mentions any of your skills
        out.append(j)
    out.sort(key=lambda x: (x["posted"] or "", x["score"]), reverse=True)  # newest first
    return out


def carry_over(jobs, source="LinkedIn"):
    """Keep earlier runs' LinkedIn jobs (still < MAX_AGE_DAYS) so a rate-limited run doesn't drop them."""
    try:
        with open(OUT) as f:
            old = json.load(f).get("jobs", [])
    except Exception:
        return jobs
    now = dt.datetime.now(dt.timezone.utc)
    have = {j["id"] for j in jobs}
    kept = [j for j in old if j.get("source") == source and j["id"] not in have and j.get("posted")
            and (now - dt.datetime.fromisoformat(j["posted"])).days <= MAX_AGE_DAYS]
    return jobs + kept


def main():
    raw, status = all_sources()
    jobs = carry_over(process(raw))
    jobs.sort(key=lambda x: (x["posted"] or "", x["score"]), reverse=True)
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
