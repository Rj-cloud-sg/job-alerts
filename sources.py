"""Get jobs from public feeds and from employers' own career sites.

Every source returns the same simple job dict:
    company, title, locations, url, posted (timestamp or None),
    source, and description (text, or None when it isn't available)

Only public, no-login endpoints are used: Workday sitemaps (listed in each
site's robots.txt), and the job data the public career pages themselves load.
"""
from __future__ import annotations

import datetime as dt
import functools
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import places

HEADERS = {"User-Agent": "job-alerts (personal job search)", "Accept": "application/json, text/xml, */*"}


class AskedToStop(Exception):
    """A site said 'too many requests'. Leave it alone for the rest of this run."""


stopped = set()


def site_group(url: str) -> str:
    """acme.wd5.myworkdayjobs.com -> wd5.myworkdayjobs.com, since those share one server."""
    host = urllib.parse.urlsplit(url).netloc
    return host.split(".", 1)[1] if "myworkdayjobs" in host else host


@functools.lru_cache(maxsize=4)  # the feeds are read twice; download them once
def get(url: str) -> str:
    if site_group(url) in stopped:
        raise AskedToStop(site_group(url))
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=40) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        if error.code == 429:
            stopped.add(site_group(url))
            raise AskedToStop(site_group(url)) from None
        raise


def get_json(url: str):
    return json.loads(get(url))


def timestamp(text: str | None) -> float | None:
    if not text:
        return None
    try:
        day = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (day if day.tzinfo else day.replace(tzinfo=dt.timezone.utc)).timestamp()


def html_to_text(markup: str | None) -> str:
    """Keep one line per bullet or paragraph, so sections can be told apart."""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", markup or "")
    text = html.unescape(text)
    text = re.sub(r"(?i)<(br|/p|/li|/h\d|/div|li|h\d|ul|ol)\b[^>]*>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ").replace("\u200b", "")
    lines = (re.sub(r"\s+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


# --- list jobs ---------------------------------------------------------------

def from_feed(url: str) -> list[dict]:
    jobs = []
    for item in get_json(url):
        if not item.get("active") or not item.get("is_visible", True):
            continue
        degrees = item.get("degrees") or []
        if degrees and "Bachelor's" not in degrees:
            continue
        jobs.append({
            "company": item["company_name"], "title": item["title"].strip(),
            "locations": item.get("locations") or [], "url": item["url"],
            "posted": item["date_posted"], "source": "new-grad feed", "description": None,
        })
    return jobs


def from_table(url: str) -> list[dict]:
    """A public list kept as a Markdown table: company, position, location, pay, link, age."""
    jobs = []
    for line in get(url).splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        link = re.search(r'<a href="([^"]+)"[^>]*>\s*<img', line)
        age = re.fullmatch(r"(\d+)d", cells[-1]) if cells else None
        if not line.startswith("|") or len(cells) < 5 or not link or not age:
            continue
        jobs.append({
            "company": html_to_text(cells[0]), "title": html_to_text(cells[1]),
            "locations": [html_to_text(cells[2])], "url": html.unescape(link.group(1)),
            "posted": time.time() - int(age.group(1)) * 86400, "source": "public list", "description": None,
        })
    return jobs


def workday_sitemap(site: str) -> str:
    """Read the site's job list. If the link's upper/lower case is off, robots.txt has the exact one."""
    try:
        return get(site + "/siteMap.xml")
    except urllib.error.HTTPError:
        listed = re.findall(r"https://\S+/siteMap\.xml", get(re.match(r"https://[^/]+", site).group(0) + "/robots.txt"))
        exact = next((link for link in listed if link.lower() == f"{site}/sitemap.xml".lower()), None)
        if not exact or exact == site + "/siteMap.xml":
            raise
        return get(exact)


def from_workday(employer: dict) -> list[dict]:
    jobs = []
    for link in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", workday_sitemap(employer["url"])):
        match = re.search(r"/job/(?:([^/]+)/)?([^/]+)_[^/_]*\d[^/]*$", html.unescape(link))
        if not match:
            continue
        place, title = match.groups()
        title = re.sub(r"_[A-Z]{1,4}$|^XMLNAME-", "", title)  # ids like "Title_R_123"
        jobs.append({
            "company": employer["name"], "title": re.sub(r"\s+", " ", title.replace("-", " ")).strip(),
            "locations": [places.from_slug(place)] if place else [], "url": html.unescape(link),
            "posted": None, "source": "employer site", "description": None,
        })
    return jobs


def from_oracle(employer: dict) -> list[dict]:
    jobs = {}
    for word in ("software", "developer", "technology", "data"):
        finder = f"findReqs;siteNumber={employer['site']},limit=100,keyword={word},sortBy=POSTING_DATES_DESC"
        data = get_json(f"{employer['url']}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
                        f"?onlyData=true&expand=requisitionList.secondaryLocations&finder={finder}")
        for item in data["items"][0]["requisitionList"]:
            extra = [place.get("Name", "") for place in item.get("secondaryLocations") or []]
            jobs[item["Id"]] = {
                "company": employer["name"], "title": item["Title"].strip(),
                "locations": [item.get("PrimaryLocation") or "", *extra],
                "url": f"{employer['url']}/hcmUI/CandidateExperience/en/sites/{employer['site']}/job/{item['Id']}",
                "posted": timestamp(item.get("PostedDate")), "source": "employer site", "description": None,
            }
    return list(jobs.values())


def from_smartrecruiters(employer: dict) -> list[dict]:
    jobs = {}
    for word in ("software", "developer", "technology"):
        data = get_json(f"https://api.smartrecruiters.com/v1/companies/{employer['board']}/postings"
                        f"?limit=100&country=us&region=MI&q={word}")
        for item in data["content"]:
            jobs[item["id"]] = {
                "company": employer["name"], "title": item["name"].strip(),
                "locations": [item["location"].get("fullLocation") or ""],
                "url": f"https://jobs.smartrecruiters.com/{employer['board']}/{item['id']}",
                "posted": timestamp(item.get("releasedDate")), "source": "employer site", "description": None,
            }
    return list(jobs.values())


def from_greenhouse(employer: dict) -> list[dict]:
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{employer['board']}/jobs?content=true")
    return [{
        "company": employer["name"], "title": item["title"].strip(),
        "locations": [item["location"]["name"]], "url": item["absolute_url"],
        "posted": timestamp(item.get("first_published") or item.get("updated_at")),
        "source": "employer site", "description": html_to_text(item.get("content")) or None,
    } for item in data["jobs"]]


def from_lever(employer: dict) -> list[dict]:
    return [{
        "company": employer["name"], "title": item["text"].strip(),
        "locations": item["categories"].get("allLocations") or [item["categories"].get("location") or ""],
        "url": item["hostedUrl"], "posted": item["createdAt"] / 1000, "source": "employer site", "description": None,
    } for item in get_json(f"https://api.lever.co/v0/postings/{employer['board']}?mode=json")]


def from_ashby(employer: dict) -> list[dict]:
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{employer['board']}?includeCompensation=true")
    return [{
        "company": employer["name"], "title": item["title"].strip(),
        "locations": [item.get("location") or "", *(place.get("location", "") for place in item.get("secondaryLocations") or [])],
        "url": item["jobUrl"], "posted": timestamp(item.get("publishedAt")), "source": "employer site",
        "description": html_to_text(item.get("descriptionHtml")) or None,
    } for item in data["jobs"] if item.get("isListed", True)]


def feed_history(url: str) -> list[tuple]:
    """Every job a feed has ever listed, open or closed: (company, link, locations, date)."""
    return [(item["company_name"], item["url"], item.get("locations") or [], item["date_posted"]) for item in get_json(url)]


def discover(history: list[tuple], known: list[dict], limit: int) -> list[dict]:
    """Find more employers by itself: any company, of any size, that has listed a
    Michigan job and uses a career site this script can read."""
    have = {(item["type"], (item.get("url") or item.get("board")).lower()) for item in known}
    found = {}
    for company, link, locations, posted in history:
        if not any(places.parse(place)[1] == "MI" and places.parse(place)[0] for place in locations):
            continue
        # Workday sites are left out: they refuse scripts that check many of them.
        if match := re.search(r"(greenhouse)\.io/([^/?]+)/jobs|jobs\.(lever)\.co/([^/]+)/|jobs\.(ashby)hq\.com/([^/]+)/|"
                              r"jobs\.(smartrecruiters)\.com/([^/]+)/", link):
            kind, board = [part for part in match.groups() if part]
        else:
            continue
        spot = (kind, board.lower())
        if spot not in have and posted > found.get(spot, (0,))[0]:
            found[spot] = (posted, {"name": company, "type": kind, "board": board})
    newest_first = sorted(found.values(), key=lambda pair: -pair[0])
    return [entry for _, entry in newest_first[:limit]]


LISTERS = {"lever": from_lever, "ashby": from_ashby, "workday": from_workday, "oracle": from_oracle,
           "smartrecruiters": from_smartrecruiters, "greenhouse": from_greenhouse}


# --- read one job's full description ------------------------------------------

def workday_api(url: str) -> str | None:
    """Turn a public Workday job link into the data link its page loads."""
    parts = urllib.parse.urlsplit(url)
    path = re.sub(r"^/[a-z]{2}(-[A-Z]{2})?(?=/)", "", parts.path)
    path = re.sub(r"/apply.*$", "", path)
    if "myworkdaysite.com" in parts.netloc:
        match = re.match(r"/recruiting/([^/]+)/([^/]+)(/job/.+)", path)
        tenant, site, rest = match.groups() if match else (None, None, None)
    else:
        match = re.match(r"/([^/]+)(/job/.+)", path)
        site, rest = match.groups() if match else (None, None)
        tenant = parts.netloc.split(".")[0]
    return f"https://{parts.netloc}/wday/cxs/{tenant}/{site}{rest}" if rest else None


def add_details(job: dict) -> bool:
    """Fill in description, exact locations, date and pay. False if unsupported."""
    url = job["url"]
    host = urllib.parse.urlsplit(url).netloc
    if job["description"]:
        return True

    if "myworkday" in host and workday_api(url):
        info = get_json(workday_api(url))["jobPostingInfo"]
        job["closed"] = info.get("posted") is False or info.get("canApply") is False
        job["title"] = info["title"].strip()
        job["locations"] = [info.get("location") or "", *(info.get("additionalLocations") or [])]
        job["posted"] = timestamp(info.get("startDate")) or job["posted"]
        job["description"] = html_to_text(info.get("jobDescription")) or None

    elif match := re.search(r"jobs\.smartrecruiters\.com/([^/]+)/(\d+)", url):
        info = get_json("https://api.smartrecruiters.com/v1/companies/%s/postings/%s" % match.groups())
        job["closed"] = info.get("active") is False
        sections = info["jobAd"]["sections"]
        job["description"] = "\n".join(
            sections[name].get("title", "") + "\n" + html_to_text(sections[name].get("text"))
            for name in ("jobDescription", "qualifications", "additionalInformation") if name in sections)
        pay = info.get("compensation") or {}
        if pay.get("min") and pay.get("max"):
            unit = "/hr" if pay.get("period") == "HOURLY" else ""
            job["salary"] = f"${pay['min']:,}–${pay['max']:,}{unit}"

    elif match := re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([^/?&]+)/jobs/(\d+)", url):
        info = get_json("https://boards-api.greenhouse.io/v1/boards/%s/jobs/%s" % match.groups())
        job["title"] = info["title"].strip()
        job["description"] = html_to_text(info.get("content")) or None

    elif match := re.search(r"jobs\.lever\.co/([^/]+)/([0-9a-f-]{36})", url):
        info = get_json("https://api.lever.co/v0/postings/%s/%s" % match.groups())
        lists = "\n".join(part["text"] + "\n" + html_to_text(part["content"]) for part in info.get("lists", []))
        job["description"] = f"{html_to_text(info.get('description'))}\n{lists}\n{html_to_text(info.get('additional'))}"

    elif match := re.search(r"(https://[^/]+oraclecloud\.com)/hcmUI/.*/sites/([^/]+)/(?:job|requisitions/preview)/(\d+)", url):
        base, site, number = match.groups()
        data = get_json(f"{base}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
                        f"?expand=all&onlyData=true&finder=ById;Id=%22{number}%22,siteNumber={site}")
        if not data["items"]:
            job["closed"] = True
            return True
        info = data["items"][0]
        job["description"] = "\n".join(
            html_to_text(info.get(name)) for name in
            ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr"))
    else:
        return read_page(job)
    return True


def read_page(job: dict) -> bool:
    """Read an ordinary career page. Many hide a tidy copy of the job in it for search engines
    (schema.org "JobPosting"), with the full description. False if this page has none."""
    page = get(job["url"])
    info = find_posting(page, job["title"])
    if not info:
        job["closed"] = bool(CLOSED.search(html_to_text(page)))
        return False
    ends = timestamp(info.get("validThrough")) if isinstance(info.get("validThrough"), str) else None
    job["closed"] = bool(ends and ends < time.time() - 86400) or bool(CLOSED.search(html_to_text(page)))
    job["description"] = "\n".join(html_to_text(info[name]) for name in ("description", "responsibilities", "qualifications")
                                   if isinstance(info.get(name), str)) or None
    pay = info.get("baseSalary")
    pay = pay.get("value") if isinstance(pay, dict) else None
    if isinstance(pay, dict) and pay.get("minValue") and pay.get("maxValue") and pay.get("unitText") in ("YEAR", "HOUR"):
        low, high = (f"${float(str(pay[key]).replace(',', '')):,.2f}".removesuffix(".00") for key in ("minValue", "maxValue"))
        job["salary"] = f"{low}–{high}" + ("/hr" if pay["unitText"] == "HOUR" else "")
    return len(job["description"] or "") >= 200


def find_posting(page: str, title: str) -> dict | None:
    """The JobPosting data in a page, if it is for this job (some pages also list other jobs)."""
    found = []
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(block.strip(), strict=False)
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        found += [item for item in items if isinstance(item, dict) and "JobPosting" in str(item.get("@type"))]
    if len(found) == 1:
        return found[0]
    return next((item for item in found if str(item.get("title", "")).strip().lower() == title.strip().lower()), None)


def follow_short_link(url: str) -> str:
    """The second feed uses go.vansh.nyc links; find the employer's real link."""
    if "go.vansh.nyc" not in url:
        return url
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=20) as response:
            return response.geturl()
    except urllib.error.HTTPError as error:  # the employer blocked us, but we still learned the link
        return error.url or url
    except OSError:
        return url


CLOSED = re.compile(r"no longer (available|accepting|open|active)|(job|position|posting|requisition) (has|have) (been )?(filled|expired|closed)|"
                    r"job (is )?(closed|expired)|page you are looking for doesn.t exist|job not found|sorry, we couldn.t find", re.I)
NOT_EMPLOYERS = re.compile(r"(indeed|ziprecruiter|glassdoor|linkedin|monster|jooble|talent|lensa|jobrapido|simplyhired)\.com$", re.I)


def is_third_party(url: str) -> bool:
    """Reposts on job boards can be stale or fake, so only employer links are sent."""
    return bool(NOT_EMPLOYERS.search(urllib.parse.urlsplit(url).netloc))
