"""Hourly early-career software job alerts, sent to a Discord webhook.

    python job_alerts.py --dry-run        show what would be sent; send and save nothing
    python job_alerts.py --check-sources  show whether each employer site is working
    python job_alerts.py --test-channels  send one test message to each Discord channel
    python job_alerts.py                  send new matches and remember them

sources.py gets the jobs, places.py handles locations, scoring.py scores them.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import places
import scoring
import sources

HERE = Path(__file__).parent
SEEN_FILE = HERE / "seen.json"
DAY = 86400


def load_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


# --- duplicates ----------------------------------------------------------------

COMPANY_ALIASES = {"gm": "general motors", "dow chemical": "dow", "ford motor": "ford", "rocket mortgage": "rocket",
                   "blue cross blue shield of mi": "blue cross blue shield of michigan", "bosch home comfort": "bosch",
                   "little caesars enterprises": "little caesars", "huntington national bank": "huntington"}


def norm_company(name: str) -> str:
    text = re.sub(r"[^a-z0-9& ]+", " ", name.lower().replace("'", ""))
    text = re.sub(r"\b(inc|llc|ltd|corp|corporation|company|companies|co|group|plc|the|insurance|financial|bank)\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return COMPANY_ALIASES.get(text, text)


def norm_title(title: str) -> str:
    text = re.sub(r"^new grad( \d{4})?:\s*", "", title.lower())
    text = text.replace("software development engineer", "software engineer")
    text = re.sub(r"\b(new (college )?grad(uate)?|graduate|early career|entry.level|20\d\d)\b", " ", text)
    text = re.sub(r"\biii\b", "3", re.sub(r"\bii\b", "2", re.sub(r"\bi\b", "1", text)))
    return re.sub(r"[^a-z0-9+#]+", " ", text).strip()


def posting_id(url: str) -> str | None:
    """The employer's own job number, which is the same however the link is written."""
    host = re.sub(r"^www\.", "", urllib.parse.urlsplit(url).netloc.lower())
    path = urllib.parse.urlsplit(url).path
    if "vansh.nyc" in host:
        return None
    if "myworkday" in host:
        match = re.search(r"_([A-Za-z]*[-_]?\d[\w]*?)(?:-\d{1,2})?(?:/apply.*)?/?$", path)
        return f"{host}:{match.group(1).lower()}" if match else f"{host}{path.lower()}"
    if match := re.search(r"(?:/|-)([0-9a-f]{8}-[0-9a-f-]{27}|\d{4,})(?:[/?-]|$)", path):
        return f"{host.replace('job-boards.', 'boards.')}:{match.group(1)}"
    return f"{host}{path.rstrip('/').lower()}"


def content_keys(job: dict) -> list[str]:
    """Company + title + place, one per location, to match listings that have no job number."""
    spots = set()
    for place in job["locations"][:12]:
        city, state = places.parse(place)
        spots.add(f"{city} {state}".lower() if state else ("remote" if places.is_us_remote(place) else city.lower()))
    base = f"{norm_company(job['company'])}|{norm_title(job['title'])}|"
    return sorted(base + spot for spot in spots or {""})


def old_key(job: dict) -> str:
    """How the first version of this script remembered jobs; keeps old alerts from repeating."""
    title = re.sub(r"^new grad( \d{4})?:\s*", "", job["title"], flags=re.I)
    place = (job["locations"] or [""])[0]
    place = "Remote" if place.startswith("Remote") else place
    return re.sub(r"\W+", "-", f"{job['company']} {title} {place}".lower()).strip("-")


def already_seen(job: dict, seen: dict) -> bool:
    number = posting_id(job["url"])
    keys = content_keys(job)
    if any(key in seen for key in job.get("old_keys") or [old_key(job)]) or (number and f"id:{number}" in seen):
        return True
    # "nonum:" was sent without a job number, so this could be the same job. "job:" is any sent job.
    return any((f"nonum:{key}" if number else f"job:{key}") in seen for key in keys)


def remember(job: dict, seen: dict, now: float) -> None:
    number = posting_id(job["url"])
    if number:
        seen[f"id:{number}"] = int(now)
    for key in content_keys(job):
        seen[f"job:{key}"] = int(now)
        if not number:
            seen[f"nonum:{key}"] = int(now)


def unique(jobs: list[dict]) -> list[dict]:
    """Merge copies from different sources; keep separate openings that share a title.

    The best copy wins: employer sites first, then links that show a job number.
    """
    jobs = sorted(jobs, key=lambda job: (job["source"] != "employer site", posting_id(job["url"]) is None))
    kept, by_number, by_key = [], {}, {}
    for job in jobs:
        job.setdefault("old_keys", [old_key(job)])
        number, mine = posting_id(job["url"]), content_keys(job)
        twin = by_number.get(number) if number else next((by_key[key] for key in mine if key in by_key), None)
        if twin:
            twin["old_keys"] += job["old_keys"]  # the copy may be one the old version already sent
            continue
        if number:
            by_number[number] = job
        for key in mine:
            by_key.setdefault(key, job)
        kept.append(job)
    return kept


# --- finding matches -------------------------------------------------------------

def collect(config: dict) -> tuple[list[dict], dict]:
    """Read every source. One broken source never stops the others."""
    jobs, report = [], {}
    readers = [(url.split("/")[3] + " feed", sources.from_feed, url) for url in config["feeds"]]
    readers += [(url.split("/")[3] + " list", sources.from_table, url) for url in config["tables"]]

    history = []
    for reader, urls in ((sources.feed_history, config["feeds"]), (sources.from_table, config["tables"])):
        for url in urls:
            try:
                rows = reader(url)
                history += [row if isinstance(row, tuple) else (row["company"], row["url"], row["locations"], row["posted"]) for row in rows]
            except Exception:
                pass  # the same problem is reported below
    employers = config["employers"] + sources.discover(history, config["employers"], config["max_discovered_employers"])
    readers += [(f"{item['name']} ({item['type']} {(item.get('board') or item['url']).split('/')[-1]})",
                 sources.LISTERS[item["type"]], item) for item in employers]
    for name, reader, where in readers:
        try:
            found = reader(where)
            report[name] = found
            jobs += found
        except Exception as error:  # a site changed or is down; report it and carry on
            report[name] = f"FAILED: {type(error).__name__}: {error}"
            print(f"{name} {report[name]}", file=sys.stderr)
        time.sleep(0.2)
    return jobs, report


def fresh(job: dict, tier: str, config: dict, now: float) -> bool:
    return job["posted"] is None or now - job["posted"] <= config["tiers"][tier]["max_age_days"] * DAY


def find_matches(jobs: list[dict], config: dict, seen: dict, now: float) -> list[dict]:
    first_look = []
    for job in unique(jobs):
        result = scoring.evaluate(job, config)
        if not result or not fresh(job, result["tier"], config, now) or already_seen(job, seen):
            continue
        if job["source"] == "employer site" and result["tier"] in ("South", "Nationwide") \
                and not re.search(scoring.ENTRY, job["title"], re.I):
            continue  # big employers post everywhere; far away, keep only clearly entry-level titles
        if f"checked:{posting_id(job['url'])}" in seen:
            continue
        first_look.append((scoring.percent(result), job))

    # Read full descriptions for the most promising jobs, best first.
    first_look.sort(key=lambda pair: -pair[0])
    matches = []
    for _, job in first_look[: config["max_details_per_run"]]:
        job["url"] = sources.follow_short_link(job["url"])
        if already_seen(job, seen) or sources.is_third_party(job["url"]):
            continue
        unread = False
        try:
            if sources.add_details(job):
                job["confirmed"] = True  # the employer's own system says it's open
                time.sleep(0.2)
        except urllib.error.HTTPError as error:
            job["closed"] = error.code in (404, 410)  # gone from the employer's site
            unread = error.code not in (404, 410)
        except sources.AskedToStop:
            unread = True
        except Exception as error:
            unread = True
            print(f"No details for {job['company']}: {job['title']} ({type(error).__name__})", file=sys.stderr)
        result = scoring.evaluate(job, config)
        if result and unread and scoring.channel(result, config) != "apply_now" and hold(job, seen, config, now):
            continue
        if result and fresh(job, result["tier"], config, now) and scoring.good_enough(result, config):
            matches.append(result)
        elif job.get("description") or job.get("closed"):
            seen[f"checked:{posting_id(job['url'])}"] = int(now)  # don't re-read it every hour
    # A checked score beats an equal preliminary one, which only judged title and location.
    matches = sorted(unique(matches), key=lambda job: (
        -(scoring.percent(job) - (15 if job["preliminary"] else 0)), -(job["posted"] or 0)))
    return group_similar(matches)


def hold(job: dict, seen: dict, config: dict, now: float) -> bool:
    """The site didn't answer. Try again on later runs before sending an unchecked alert."""
    for attempt in range(1, config["retries_before_sending"] + 1):
        key = f"held:{attempt}:{posting_id(job['url'])}"
        if key not in seen:
            seen[key] = int(now)
            return True
    return False


def group_similar(matches: list[dict]) -> list[dict]:
    """Separate openings with the same company, title and place share one message."""
    groups = {}
    for job in matches:
        title = norm_title(re.sub(r"\(.*?\)", "", job["title"]))
        key = (norm_company(job["company"]), title, places.parse(job["locations"][0]))
        if key in groups:
            groups[key]["also"].append(job)
        else:
            groups[key] = {**job, "also": []}
    return list(groups.values())


# --- messages ----------------------------------------------------------------------

def format_job(job: dict) -> str:
    """Only shows what the posting says. Lines with nothing known are left out."""
    def show(place):
        city, state = places.parse(place)
        return f"{city}, {state}" if city and state else (state and places.STATES[state]) or place
    where = list(dict.fromkeys(show(place) for place in job["locations"]))
    more = f" +{len(where) - 3} more" if len(where) > 3 else ""
    when = f" | posted {time.strftime('%b %d', time.gmtime(job['posted']))}" if job["posted"] else ""
    score = f"**{job['score']}/{job['max_score']}**"
    if job["preliminary"]:
        score += " (preliminary: title and location only, qualifications not checked)"
    lines = [f"**{job['company']}: {job['title']}**", f"{'; '.join(where[:3])}{more} ({job['tier']}){when}", f"Match {score}"]
    facts = [f"Experience: {job['required_years']}"] if job["required_years"] else []
    facts += [f"Pay: {job['salary']}"] if job.get("salary") else []
    facts += [job["timing"]] if job["timing"] else []
    if facts:
        lines.append(" | ".join(facts))
    if job["matches"]:
        lines.append("Matches: " + ", ".join(job["matches"]))
    if job["gaps"]:
        lines.append("Gaps: " + "; ".join(job["gaps"][:3]))
    lines.append("Confirmed open on the employer's site" if job.get("confirmed") else "Not confirmed open: check before applying")
    lines.append(f"<{job['url']}>")
    if also := job.get("also"):
        lines.append(f"{len(also)} more opening(s) with this title: " + " ".join(f"<{other['url']}>" for other in also[:3]))
    return "\n".join(lines)


def send(webhook: str, text: str) -> None:
    body = json.dumps({"content": text[:2000], "allowed_mentions": {"parse": []}}).encode()
    request = urllib.request.Request(
        webhook, data=body,
        headers={"Content-Type": "application/json", "User-Agent": "job-alerts"},
    )
    for _ in range(3):
        try:
            urllib.request.urlopen(request, timeout=30).close()
            return
        except urllib.error.HTTPError as error:
            if error.code != 429:  # 429 = sending too fast, so wait and retry
                raise
            time.sleep(float(error.headers.get("Retry-After", 2)))
    raise RuntimeError("Discord kept rate-limiting the message")


CHANNELS = {"apply_now": "DISCORD_WEBHOOK_APPLY_NOW", "new_grad": "DISCORD_WEBHOOK_NEW_GRAD", "worth_a_look": "DISCORD_WEBHOOK_URL"}


def webhook_for(name: str) -> str | None:
    """A channel with no webhook set up uses the original one, so nothing is lost."""
    return os.environ.get(CHANNELS[name]) or os.environ.get("DISCORD_WEBHOOK_URL")


def test_channels() -> int:
    for name, variable in CHANNELS.items():
        if os.environ.get(variable):
            send(os.environ[variable], f"Test: {name.replace('_', '-')} alerts will arrive here.")
            print(f"{name}: sent")
        else:
            print(f"{name}: {variable} is not set")
    return 0


def check_sources(report: dict) -> None:
    for name, found in report.items():
        if isinstance(found, str):
            print(f"  {name}: {found}")
        else:
            michigan = sum(places.best(job["locations"])[0] in ("Detroit area", "Michigan") for job in found)
            print(f"  {name}: {len(found)} jobs, {michigan} in Michigan")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check-sources", action="store_true")
    parser.add_argument("--test-channels", action="store_true")
    args = parser.parse_args()

    if args.test_channels:
        return test_channels()

    config = json.loads((HERE / "config.json").read_text())
    if args.dry_run:
        config["retries_before_sending"] = 0  # show everything, even jobs that would wait for another try
    seen = load_json(SEEN_FILE, {})
    now = time.time()

    jobs, report = collect(config)
    if args.check_sources:
        check_sources(report)
        return 0
    if not jobs:
        return 1  # everything failed; a red X on GitHub tells you

    matches = find_matches(jobs, config, seen, now)
    failed = sum(isinstance(found, str) for found in report.values())
    print(f"{len(jobs)} listings read, {len(matches)} new matches, {failed} sources failed")
    print(f"{sum(not job['preliminary'] for job in matches)} of {len(matches)} had their full description read")
    if args.dry_run:
        for name in CHANNELS:
            group = [job for job in matches if scoring.channel(job, config) == name]
            print(f"\n===== {name.replace('_', '-')}: {len(group)} =====\n")
            print("\n\n".join(format_job(job) for job in group))
        return 0

    if not os.environ.get("DISCORD_WEBHOOK_URL"):
        print("DISCORD_WEBHOOK_URL is not set", file=sys.stderr)
        return 1

    # Anything over the cap stays unseen and goes out on the next run.
    try:
        order = list(CHANNELS)
        matches.sort(key=lambda job: order.index(scoring.channel(job, config)))  # keeps best-first inside each
        for job in matches[: config["max_alerts_per_run"]]:
            send(webhook_for(scoring.channel(job, config)), format_job(job))
            for sent in (job, *job.get("also", [])):
                remember(sent, seen, now)
            time.sleep(0.5)
    finally:
        limits = {"checked": 21, "held": 10}  # look again after 3 weeks in case a posting was edited
        keep = {key: sent for key, sent in seen.items() if now - sent < limits.get(key.split(":")[0], 120) * DAY}
        SEEN_FILE.write_text(json.dumps(keep, indent=0, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
