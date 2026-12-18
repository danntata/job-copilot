"""The five job systems that publish their boards as public data: Ashby, Greenhouse, Lever,
Workable and SmartRecruiters.

Everything here is about one board at a time and touches no database: reading an address someone
pasted, guessing a board name from a company name, reading a board, turning a posting into a job,
and deciding whether a job is worth keeping. Requests only ever go to the systems' own API hosts,
built from a checked slug; a pasted address is parsed, never fetched.
"""

from __future__ import annotations

import html
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import httpx

SYSTEMS = ("ashby", "greenhouse", "lever", "workable", "smartrecruiters")
LABELS = {"ashby": "Ashby", "greenhouse": "Greenhouse", "lever": "Lever", "workable": "Workable",
          "smartrecruiters": "SmartRecruiters"}
TIMEOUT = 5.0
PAUSE = 0.3          # seconds between requests to the same system
SR_MAX_PAGES = 10    # SmartRecruiters pages of 100 postings

ANYWHERE = "Anywhere"
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


class BoardError(Exception):
    """A board couldn't be read. The message is one short line for the owner."""


def valid_slug(slug: str) -> bool:
    return bool(SLUG.match(slug or "")) and ".." not in slug


# ------------------------------------------------------------------ addresses

# host -> (system, region); the slug is the first part of the path
HOSTS = {
    "jobs.ashbyhq.com": ("ashby", ""),
    "job-boards.greenhouse.io": ("greenhouse", ""),
    "boards.greenhouse.io": ("greenhouse", ""),
    "jobs.lever.co": ("lever", ""),
    "jobs.eu.lever.co": ("lever", "eu"),
    "apply.workable.com": ("workable", ""),
    "jobs.smartrecruiters.com": ("smartrecruiters", ""),
    "careers.smartrecruiters.com": ("smartrecruiters", ""),
}
ADDRESS = re.compile(r"^(https?://)?[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(:\d+)?([/?#]\S*)?$", re.I)
NOT_SLUGS = {"j", "embed", "jobs", "api", "v1"}


def board_url(system: str, slug: str, region: str = "") -> str:
    """The public board page the owner can open."""
    return {
        "ashby": f"https://jobs.ashbyhq.com/{slug}",
        "greenhouse": f"https://job-boards.greenhouse.io/{slug}",
        "lever": f"https://jobs{'.eu' if region == 'eu' else ''}.lever.co/{slug}",
        "workable": f"https://apply.workable.com/{slug}/",
        "smartrecruiters": f"https://jobs.smartrecruiters.com/{slug}",
    }[system]


def _name_from_host(host: str) -> str:
    labels = [l for l in host.split(".") if l not in ("www", "careers", "career", "jobs", "apply", "join")]
    return (labels[0] if labels else host).replace("-", " ").title()


def parse_line(line: str) -> dict:
    """One pasted line: a company name, a known board address, or another careers page."""
    line = (line or "").strip()
    out = {"company": line, "ats": "", "slug": "", "region": "", "careers_url": ""}
    if not line or " " in line or not ADDRESS.match(line):
        return out
    url = line if re.match(r"^https?://", line, re.I) else "https://" + line
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.")
    out["careers_url"] = url
    out["company"] = _name_from_host(host)
    if host not in HOSTS:
        return out
    system, region = HOSTS[host]
    segs = [s for s in parts.path.split("/") if s]
    slug = segs[0] if segs else ""
    if system == "greenhouse" and slug == "embed":
        slug = (parse_qs(parts.query).get("for") or [""])[0]
    if slug in NOT_SLUGS or not valid_slug(slug):
        return out
    out.update(ats=system, slug=slug, region=region, careers_url=board_url(system, slug, region),
               company=slug.replace("-", " ").replace("_", " ").title())
    return out


SUFFIXES = r"\b(inc|incorporated|ltd|limited|llc|l\.l\.c|w\.?l\.?l|plc|gmbh|group|company|co|corp|q\.?p\.?s\.?c|q\.?s\.?c)\b\.?"


def slug_candidates(name: str) -> list[str]:
    """Board names a company is likely to use: 'Arab Solutions WLL' -> arabsolutions, arab-solutions."""
    s = re.sub(r"\(.*?\)", " ", (name or "").lower())
    s = re.sub(SUFFIXES, " ", s)
    words = re.sub(r"[^a-z0-9]+", " ", s).split()
    out = []
    for c in ("".join(words), "-".join(words)):
        if c and valid_slug(c) and c not in out:
            out.append(c)
    return out


# ------------------------------------------------------------------- filters

BUILT_IN_TERMS = [
    "security", "cyber", "cybersecurity", "GRC", "risk", "compliance", "audit", "auditor", "privacy",
    "IAM", "identity", "SOC", "detection", "incident", "DevSecOps", "infrastructure", "cloud", "platform",
]


def _phrase(term: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(term.lower().strip()) + r"(?![a-z0-9])")


def title_matches(title: str, keywords) -> bool:
    t = (title or "").lower()
    return any(k and k.strip() and _phrase(k).search(t) for k in keywords)


QATAR = re.compile(r"\b(qatar|doha|lusail|al wakrah|al rayyan|ras laffan|mesaieed)\b")
# A remote job naming one of these is open to the owner's region.
OPEN = re.compile(r"\b(anywhere|worldwide|world wide|global|globally|international|emea|europe|middle east|"
                  r"mena|gcc|gulf|uae|united arab emirates|dubai|abu dhabi|saudi|ksa|riyadh|bahrain|kuwait|oman|"
                  r"qatar)\b")
# A remote job naming only these is limited to somewhere else.
CLOSED = re.compile(r"\b(us|u\.s\.|usa|united states|canada|amer|americas|north america|latam|latin america|"
                    r"south america|brazil|mexico|argentina|colombia|apac|asia|asia pacific|india|australia|"
                    r"new zealand|japan|singapore|philippines|china|korea|indonesia|vietnam|malaysia|pakistan)\b")
CLOSED_CODES = {"us", "ca", "br", "mx", "ar", "co", "in", "au", "nz", "jp", "sg", "ph", "cn", "kr", "id", "vn",
                "my", "pk"}


# A remote job naming one of these can be done from Qatar; anything else named is a place to live in.
GLOBAL = re.compile(r"\b(anywhere|worldwide|world wide|global|globally|international|emea|middle east|mena|gcc|"
                    r"gulf|qatar|doha)\b")
REMOTE_WORDS = re.compile(r"\b(remote|fully|100%|work from home|wfh|distributed|first)\b")


def location_fits(job: dict, remote_only: bool = False) -> bool:
    """In Qatar in any work mode, or remote and not clearly limited to a place outside the Gulf and EMEA.
    remote_only: outside Qatar, only remote jobs that can be done from Qatar, so a remote job naming
    one country (other than Qatar) or a region without it is out. Jobs in Qatar keep every work mode."""
    text = (job.get("location") or "").lower()
    hint = (job.get("country_hint") or "").lower().strip()
    if QATAR.search(text) or hint in ("qa", "qatar"):
        return True
    if remote_only:
        if (job.get("work_mode") or "").lower() != "remote":
            return False
        if GLOBAL.search(text):
            return True
        if hint and hint not in ("qa", "qatar"):
            return False
        return re.sub(r"[^a-z]", "", REMOTE_WORDS.sub("", text)) == ""
    if (job.get("work_mode") or "").lower() != "remote":
        return False
    if OPEN.search(text):
        return True
    if CLOSED.search(text) or hint in CLOSED_CODES or CLOSED.fullmatch(hint or "-"):
        return False
    return True


# ------------------------------------------------------------------ requests

def _get(client: httpx.Client, url: str):
    try:
        r = client.get(url, timeout=TIMEOUT, follow_redirects=False)
    except httpx.TimeoutException:
        raise BoardError("timed out") from None
    except httpx.HTTPError:
        raise BoardError("couldn't reach the job board") from None
    if r.status_code == 404:
        raise BoardError("board not found")
    if r.status_code == 429:
        raise BoardError("the job board answered 429 (too many requests); try later")
    if r.status_code != 200:
        raise BoardError(f"the job board answered {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise BoardError("the job board sent something unexpected") from None


def _api(system: str, slug: str, region: str = "") -> str:
    return {
        "ashby": f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
        "greenhouse": f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
        "lever": f"https://api{'.eu' if region == 'eu' else ''}.lever.co/v0/postings/{slug}?mode=json",
        "workable": f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true",
        "smartrecruiters": f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100",
    }[system]


def fetch_postings(client: httpx.Client, system: str, slug: str, region: str = "", max_pages: int = SR_MAX_PAGES) -> list[dict]:
    """Every open posting on a board, as the system sends it."""
    if system not in SYSTEMS:
        raise BoardError(f"{system} isn't one of the systems the app reads")
    if not valid_slug(slug):
        raise BoardError("the board name isn't valid")
    url = _api(system, slug, region)
    data = _get(client, url)
    if system == "lever":
        if not isinstance(data, list):
            raise BoardError("board not found")
        return data
    if system == "smartrecruiters":
        posts, offset = list(data.get("content") or []), 0
        total = int(data.get("totalFound") or 0)
        for _ in range(max_pages - 1):
            offset += 100
            if offset >= total:
                break
            time.sleep(PAUSE)
            posts += _get(client, f"{url}&offset={offset}").get("content") or []
        return posts
    return list((data or {}).get("jobs") or [])


def posting_detail(client: httpx.Client, system: str, slug: str, raw: dict) -> dict:
    """SmartRecruiters lists postings without their text; the others already have it."""
    if system != "smartrecruiters":
        return raw
    pid = str(raw.get("id") or "")
    if not valid_slug(pid) or not valid_slug(slug):
        raise BoardError("the posting id isn't valid")
    time.sleep(PAUSE)
    return _get(client, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{pid}")


# ------------------------------------------------------------- posting -> job

class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.out.append("\n• ")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCK or tag == "li":
            self.out.append("\n")

    def handle_data(self, data):
        self.out.append(data)


def html_to_text(s: str) -> str:
    if not s:
        return ""
    p = _Text()
    p.feed(s)
    p.close()
    text = "".join(p.out).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", l).strip() for l in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _join(*parts: str) -> str:
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def title_of(system: str, raw: dict) -> str:
    key = {"lever": "text", "smartrecruiters": "name"}.get(system, "title")
    return (raw.get(key) or "").strip()


def _iso(value) -> str | None:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value / 1000, timezone.utc).replace(microsecond=0).isoformat()
    return value or None


def _mode(value: str) -> str:
    v = (value or "").lower().replace("-", "").replace(" ", "")
    return {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "inoffice": "onsite"}.get(v, "")


def to_job(system: str, raw: dict, company: str) -> dict:
    """A posting as Job Copilot stores it, with the full description as plain text."""
    if system == "ashby":
        locs = [raw.get("location") or ""] + [l.get("location") or "" for l in raw.get("secondaryLocations") or []]
        location = "; ".join(l for l in locs if l)
        mode = "remote" if raw.get("isRemote") else _mode(raw.get("workplaceType"))
        hint = ((raw.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or ""
        url, apply_url, posted = raw.get("jobUrl"), raw.get("applyUrl"), raw.get("publishedAt")
        description = raw.get("descriptionPlain") or html_to_text(raw.get("descriptionHtml") or "")
    elif system == "greenhouse":
        location = (raw.get("location") or {}).get("name") or ""
        mode = "remote" if re.search(r"\bremote\b", location, re.I) else ""
        hint = ""
        url = apply_url = raw.get("absolute_url")
        posted = raw.get("first_published") or raw.get("updated_at")
        description = html_to_text(html.unescape(raw.get("content") or ""))
    elif system == "lever":
        cats = raw.get("categories") or {}
        location = "; ".join(cats.get("allLocations") or [cats.get("location") or ""])
        mode = _mode(raw.get("workplaceType"))
        hint = raw.get("country") or ""
        url, apply_url, posted = raw.get("hostedUrl"), raw.get("applyUrl"), _iso(raw.get("createdAt"))
        sections = [_join(l.get("text") or "", html_to_text(l.get("content") or "")) for l in raw.get("lists") or []]
        description = _join(raw.get("descriptionPlain") or html_to_text(raw.get("description") or ""),
                            *sections, raw.get("additionalPlain") or "")
    elif system == "workable":
        places = raw.get("locations") or [{"city": raw.get("city"), "country": raw.get("country")}]
        location = "; ".join(", ".join(x for x in (p.get("city"), p.get("country")) if x) for p in places)
        mode = "remote" if raw.get("telecommuting") else ""
        hint = raw.get("country") or ""
        url, apply_url, posted = raw.get("url"), raw.get("application_url"), raw.get("published_on")
        description = _join(*(html_to_text(raw.get(k) or "") for k in ("description", "requirements", "benefits")))
    elif system == "smartrecruiters":
        loc = raw.get("location") or {}
        location = loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
        mode = "remote" if loc.get("remote") else ("hybrid" if loc.get("hybrid") else "")
        hint = loc.get("country") or ""
        url, apply_url, posted = raw.get("postingUrl"), raw.get("applyUrl") or raw.get("postingUrl"), raw.get("releasedDate")
        sections = ((raw.get("jobAd") or {}).get("sections") or {}).values()
        description = _join(*(_join(s.get("title") or "", html_to_text(s.get("text") or "")) for s in sections
                              if html_to_text(s.get("text") or "")))
    else:
        raise ValueError(system)
    in_qatar = bool(QATAR.search(location.lower())) or hint.lower() in ("qa", "qatar")
    country = "Qatar" if in_qatar else (ANYWHERE if mode == "remote" else (hint if len(hint) > 2 else hint.upper()))
    return {
        "title": title_of(system, raw), "company": company, "location": location, "country": country,
        "country_hint": hint, "work_mode": mode, "url": url or "", "apply_url": apply_url or url or "",
        "posted_at": posted, "description": description, "source": system,
    }
