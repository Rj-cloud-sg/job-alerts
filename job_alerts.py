"""Hourly new-grad job alerts, scored for my locations and skills.

Reads public JSON job feeds, scores each posting, and sends new matches to a
Discord webhook. Standard library only.

    python job_alerts.py --dry-run    print matches, send and save nothing
    python job_alerts.py              send new matches and remember them
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
SEEN_FILE = HERE / "seen.json"
DAY = 86400


def load_json(path: Path, default):
    return json.loads(path.read_text()) if path.exists() else default


def fetch(url: str) -> list[dict]:
    request = urllib.request.Request(url, headers={"User-Agent": "job-alerts"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def job_key(job: dict) -> str:
    """Same company + title + first location = same job, even across feeds."""
    title = re.sub(r"^new grad( \d{4})?:\s*", "", job["title"], flags=re.I)
    place = (job.get("locations") or [""])[0]
    place = "Remote" if place.startswith("Remote") else place
    return re.sub(r"\W+", "-", f"{job['company_name']} {title} {place}".lower()).strip("-")


def best_location(job: dict, tiers: dict) -> tuple[int, str]:
    text = " | ".join(job.get("locations") or [])
    hits = [
        (tier["points"], name)
        for name, tier in tiers.items()
        if any(re.search(re.escape(term) + r"\b", text) for term in tier["terms"])
    ]
    return max(hits, default=(0, ""))


def score(job: dict, config: dict, now: float) -> tuple[int, str]:
    """Return (score, location label). A score of 0 means 'not a match'."""
    title = job["title"]
    if not job.get("active") or not job.get("is_visible", True):
        return 0, ""
    if now - job["date_posted"] > config["max_age_days"] * DAY:
        return 0, ""
    degrees = job.get("degrees") or []
    if degrees and "Bachelor's" not in degrees:
        return 0, ""
    if re.search(config["exclude_title"], title, re.I):
        return 0, ""

    place_points, label = best_location(job, config["location_tiers"])
    title_points = max(
        (pts for rx, pts in config["title_points"].items() if re.search(rx, title, re.I)),
        default=0,
    )
    if not place_points or not title_points:
        return 0, ""
    bonus = sum(pts for rx, pts in config["bonus_points"].items() if re.search(rx, title, re.I))
    return place_points + title_points + bonus, label


def find_matches(jobs: list[dict], config: dict, seen: dict, now: float) -> list[dict]:
    matches = {}
    for job in jobs:
        points, label = score(job, config, now)
        key = job_key(job)
        if points >= config["min_score"] and key not in seen and key not in matches:
            matches[key] = {**job, "key": key, "score": points, "label": label}
    return sorted(matches.values(), key=lambda j: (-j["score"], -j["date_posted"]))


def format_job(job: dict) -> str:
    places = ", ".join(job["locations"][:3])
    posted = time.strftime("%b %d", time.gmtime(job["date_posted"]))
    return (
        f"**{job['company_name']}: {job['title']}**\n"
        f"{places} | {job['label']} | score {job['score']} | posted {posted}\n"
        f"<{job['url']}>"
    )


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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    config = json.loads((HERE / "config.json").read_text())
    seen = load_json(SEEN_FILE, {})
    now = time.time()

    jobs, failures = [], 0
    for url in config["feeds"]:
        try:
            jobs += fetch(url)
        except (OSError, ValueError) as error:
            failures += 1
            print(f"Feed failed: {url} ({error})", file=sys.stderr)
    if failures == len(config["feeds"]):
        return 1  # makes the GitHub run fail, so GitHub can notify you

    matches = find_matches(jobs, config, seen, now)
    print(f"{len(jobs)} listings read, {len(matches)} new matches")
    if args.dry_run:
        print("\n\n".join(format_job(job) for job in matches))
        return 0

    webhook = os.environ.get("DISCORD_WEBHOOK_URL")
    if not webhook:
        print("DISCORD_WEBHOOK_URL is not set", file=sys.stderr)
        return 1

    # Anything over the cap stays unseen and goes out on the next run.
    try:
        for job in matches[: config["max_alerts_per_run"]]:
            send(webhook, format_job(job))
            seen[job["key"]] = int(now)
            time.sleep(0.5)
    finally:
        keep = {key: sent for key, sent in seen.items() if now - sent < 90 * DAY}
        SEEN_FILE.write_text(json.dumps(keep, indent=0, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
