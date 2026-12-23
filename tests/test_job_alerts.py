import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import job_alerts as ja

CONFIG = json.loads((ROOT / "config.json").read_text())
NOW = 1_800_000_000


def job(title="Software Engineer 1", places=("Detroit, MI",), **extra):
    return {"company_name": "Acme", "title": title, "locations": list(places), "active": True,
            "date_posted": NOW - 3600, "url": "https://example.com", **extra}


def points(**kw):
    return ja.score(job(**kw), CONFIG, NOW)[0]


def test_detroit_beats_michigan_beats_ohio_beats_south():
    scores = [points(places=[p]) for p in ("Detroit, MI", "Lansing, MI", "Columbus, OH", "Austin, TX")]
    assert scores == sorted(scores, reverse=True) and len(set(scores)) == 4


@pytest.mark.parametrize("title", ["Senior Software Engineer", "Software Engineer III", "Software Engineer 2",
                                   "Embedded Software Engineer", "Software Engineer Intern", "Nurse"])
def test_wrong_titles_are_rejected(title):
    assert points(title=title) == 0


def test_mixed_level_posting_is_kept():
    assert points(title="Software Development Engineer I, II & III") > 0


def test_rejects_old_closed_masters_only_and_far_away():
    assert points(date_posted=NOW - 30 * ja.DAY) == 0
    assert points(active=False) == 0
    assert points(degrees=["Master's"]) == 0
    assert points(places=["Seattle, WA"]) == 0


def test_stepping_stone_role_in_detroit_matches():
    assert points(title="Technology Rotation Program") >= CONFIG["min_score"]


def test_same_job_in_two_feeds_alerts_once_and_seen_jobs_are_skipped():
    pair = [job(), job(title="New Grad 2027: Software Engineer 1")]
    found = ja.find_matches(pair, CONFIG, {}, NOW)
    assert len(found) == 1
    assert ja.find_matches(pair, CONFIG, {found[0]["key"]: NOW}, NOW) == []


def test_failed_send_is_not_marked_seen(monkeypatch, tmp_path):
    sent = []

    def flaky(_, text):
        if sent:
            raise RuntimeError("down")
        sent.append(text)

    monkeypatch.setattr(ja, "SEEN_FILE", tmp_path / "seen.json")
    monkeypatch.setattr(ja, "fetch", lambda url: [job(), job(title="Python Developer")])
    monkeypatch.setattr(ja, "send", flaky)
    monkeypatch.setattr(ja.time, "time", lambda: NOW)
    monkeypatch.setattr(ja.time, "sleep", lambda s: None)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "x")
    monkeypatch.setattr(sys, "argv", ["job_alerts.py"])
    with pytest.raises(RuntimeError):
        ja.main()
    assert len(json.loads((tmp_path / "seen.json").read_text())) == 1
