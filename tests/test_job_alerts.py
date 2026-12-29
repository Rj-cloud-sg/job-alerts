import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import job_alerts as ja
import places
import postings
import scoring
import sources

CONFIG = json.loads((ROOT / "config.json").read_text())
NOW = 1_798_050_000  # Dec 23, 2026


def job(title="Software Engineer 1", where=("Detroit, MI",), text=None, **extra):
    return {"company": "Acme", "title": title, "locations": list(where), "source": "new-grad feed",
            "url": "https://example.com/jobs/12345", "posted": NOW - 3600,
            "description": sources.html_to_text(text) if text else None, **extra}


def score(*args, **kwargs):
    return scoring.evaluate(job(*args, **kwargs), CONFIG)


# --- locations

@pytest.mark.parametrize("where, tier", [
    ("Detroit, MI", "Detroit area"), ("Ann Arbor, MI - Hybrid", "Detroit area"), ("Dearborn, MI, United States", "Detroit area"),
    ("Troy, Michigan, US", "Detroit area"), ("Lansing, MI", "Michigan"), ("Michigan", "Michigan"), ("Grand Rapids, MI", "Michigan"),
    ("Troy, NY", "Nationwide"), ("Pontiac, IL", "Midwest neighbor"), ("Grand Rapids, MN - Onsite", "Nationwide"),
    ("Michigan City, IN", "Midwest neighbor"), ("Milwaukee, WI", "Midwest neighbor"), ("Karnataka, IN", None),
    ("Ontario, OH", "Midwest neighbor"), ("Toronto, ON, Canada", None), ("Remote in Canada", None), ("LA", "Nationwide"),
    ("Austin, TX", "South"), ("Remote in USA", "Nationwide"), ("USA - Remote", "Nationwide"), ("London, UK", None),
])
def test_area(where, tier):
    assert places.tier_of(where) == tier


def test_every_location_counts_and_the_best_is_shown_first():
    captech = ["Philadelphia, PA", "Richmond, VA", "Charlotte, NC", "Columbus, OH"]
    tier, ordered = places.best(captech)
    assert (tier, ordered[0]) == ("Midwest neighbor", "Columbus, OH") and len(ordered) == 4
    assert places.best(["Seattle, WA", "Detroit, MI"])[0] == "Detroit area"
    assert places.best(list(places.STATES.values()))[0] == "Nationwide"


def test_area_order():
    totals = [score(where=[w])["score"] for w in ("Detroit, MI", "Lansing, MI", "Columbus, OH", "Austin, TX", "Boston, MA")]
    assert totals == sorted(totals, reverse=True) and len(set(totals)) == 5


# --- scoring on real postings

def test_magna_entry_level_python_role_scores_high():
    result = score("Junior AI Engineer", ["Troy, Michigan, US"], postings.MAGNA)
    assert result["score"] >= 80 and result["max_score"] == 100 and not result["preliminary"]
    assert result["required_years"] == "0–2 years"
    assert {"Python", "SQL", "REST APIs", "Git"} <= set(result["matches"])


def test_preferred_years_are_not_required_years():
    result = score("Software Engineer I", text=postings.ROCKET)
    assert result["required_years"] is None
    assert not any("Required, not on resume" in gap for gap in result["gaps"])  # "such as C#, Python..." is met by Python


def test_auto_owners():
    result = score("Software Developer", ["Lansing, MI"], postings.AUTO_OWNERS)
    assert result["salary"] is None and result["required_years"] is None
    assert "Java" in result["matches"] and scoring.good_enough(result, CONFIG)


def test_ally_minimum_years_and_pay():
    result = score("Cloud Engineer", ["Detroit, MI", "Charlotte, NC"], postings.ALLY)
    assert result["required_years"] == "1+ years" and result["salary"] == "$65,000–$115,000"
    assert "Preferred only: AWS" in result["gaps"]


def test_masters_and_years_push_a_job_down():
    result = score("SRE Engineer", ["Dearborn, MI, United States"], postings.FORD_SRE)
    assert "Master's degree required" in result["gaps"]
    assert result["required_years"] == "2 years" and result["salary"] == "$108,950–$190,206.72"
    assert result["score"] < score("Junior AI Engineer", ["Troy, MI"], postings.MAGNA)["score"] - 20


def test_argonne_lower_level_counts_and_citizenship_is_flagged():
    result = score("Assistant Software Engineer", ["Lemont, IL"], postings.ARGONNE)
    assert result["required_years"] == "0+ years" and "U.S. citizenship required" in result["gaps"]


def test_gpa_is_reported_not_judged():
    result = score("Entry Level Software Engineer", ["Chicago, IL"], postings.DMC)
    assert "Minimum GPA listed: 3.4" in result["gaps"] and result["salary"] == "$87,500–$97,500"


def test_quantum_scores_below_general_software():
    text = postings.MAGNA
    general = score("Software Engineer", ["Chicago, IL"], text)
    quantum = score("Quantum Software Engineer - Compiler & Control Systems", ["Chicago, IL"], text)
    assert quantum["score"] <= general["score"] - 10
    assert any("Specialized" in gap for gap in quantum["gaps"])


def test_graduation_window():
    filler = "<p>Build and test software applications with our team in Python and SQL every single day.</p>" * 4
    late = score(text=filler + "<p>Graduating December 2028 and beyond</p>")
    ok = score(text=filler + "<p>Graduating between December 2026 and June 2027</p>")
    assert any("Graduation" in gap for gap in late["gaps"]) and not any("Graduation" in gap for gap in ok["gaps"])
    assert late["score"] < ok["score"]


def test_no_description_is_preliminary():
    result = score()
    assert result["preliminary"] and result["max_score"] == 65 and not result["matches"]
    assert "preliminary" in ja.format_job(result) and "Pay" not in ja.format_job(result)


@pytest.mark.parametrize("title", ["Senior Software Engineer", "Software Engineer III", "Software Engineer 2", "Nurse",
                                   "Embedded Software Engineer", "Software Developer Internship", "Cloud Architect"])
def test_rejected_titles(title):
    assert score(title) is None


def test_kept_titles():
    assert score("Software Development Engineer I, II & III") and score("Technology Rotation Program")


def test_too_much_experience_is_rejected():
    assert score(text="<p>Requirements</p><p>5+ years of software development experience</p>" + "<p>We build software.</p>" * 20) is None


# --- sources

def test_workday_sitemap(monkeypatch):
    monkeypatch.setattr(sources, "get", lambda url: postings.SITEMAP)
    found = sources.from_workday({"name": "Auto-Owners", "url": "https://x"})
    assert [(j["title"], j["locations"]) for j in found][:2] == [
        ("Analytics Web Developer", ["Lansing, MI"]), ("Telephonic Nurse Case Manager", ["Lansing, MI"])]
    assert found[3]["locations"] == ["Battle Creek, MI"] and len(found) == 4


def test_workday_wrong_capital_letters(monkeypatch):
    def get(url):
        if url.endswith("robots.txt"):
            return "Sitemap: https://ally.wd1.myworkdayjobs.com/Ally/siteMap.xml User-agent: *"
        if "/ally/" in url:
            raise sources.urllib.error.HTTPError(url, 404, "no", {}, None)
        return postings.SITEMAP
    monkeypatch.setattr(sources, "get", get)
    assert len(sources.from_workday({"name": "Ally", "url": "https://ally.wd1.myworkdayjobs.com/ally"})) == 4


@pytest.mark.parametrize("link, api", [
    ("https://aoins.wd5.myworkdayjobs.com/en-US/AutoOwners/job/Lansing-MI/Dev_R_1", "https://aoins.wd5.myworkdayjobs.com/wday/cxs/aoins/AutoOwners/job/Lansing-MI/Dev_R_1"),
    ("https://wd3.myworkdaysite.com/recruiting/magna/Magna/job/Troy-Michigan-US/AI_R2-1", "https://wd3.myworkdaysite.com/wday/cxs/magna/Magna/job/Troy-Michigan-US/AI_R2-1"),
])
def test_workday_data_link(link, api):
    assert sources.workday_api(link) == api


def test_smartrecruiters_details(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url: postings.CAPTECH)
    item = job("Data Engineering Associate Consultant", ["Columbus, OH"], url="https://jobs.smartrecruiters.com/CapTechConsulting/744000168303097")
    assert sources.add_details(item)
    result = scoring.evaluate(item, CONFIG)
    assert result["salary"] == "$84,000–$88,000" and not any("Graduation" in gap for gap in result["gaps"])


def test_one_broken_source_does_not_stop_the_rest(monkeypatch):
    def broken(_):
        raise OSError("down")
    monkeypatch.setattr(sources, "from_feed", lambda url: [job()])
    monkeypatch.setattr(sources, "from_table", broken)
    monkeypatch.setattr(sources, "feed_history", lambda url: [])
    monkeypatch.setattr(sources, "LISTERS", dict.fromkeys(sources.LISTERS, broken))
    monkeypatch.setattr(ja.time, "sleep", lambda s: None)
    jobs, report = ja.collect(CONFIG)
    assert len(jobs) == 2 and sum(isinstance(found, str) for found in report.values()) == len(CONFIG["employers"]) + 1


def test_discovers_michigan_employers_of_any_size():
    history = [
        ("K Group", "https://jobs.lever.co/kgroupcompanies/8d1d2f1a-a229-45e0-b7db-e436f9d3a52d", ["Grand Rapids, MI"], 5),
        ("Atomic", "https://boards.greenhouse.io/atomic/jobs/12345", ["Ann Arbor, MI +1"], 9),
        ("Workday user", "https://ally.wd1.myworkdayjobs.com/en-US/ally/job/Detroit-MI/Cloud-Engineer_R1", ["Detroit, MI"], 9),
        ("Elsewhere", "https://jobs.lever.co/elsewhere/1", ["Austin, TX"], 9),
        ("Known", "https://jobs.lever.co/known/1", ["Detroit, MI"], 9),
    ]
    found = sources.discover(history, [{"type": "lever", "board": "known"}], 10)
    assert found == [{"name": "Atomic", "type": "greenhouse", "board": "atomic"},
                     {"name": "K Group", "type": "lever", "board": "kgroupcompanies"}]


def test_public_list_table(monkeypatch):
    row = ('| <a href="https://www.ally.com/"><strong>Ally Bank</strong></a> | Cloud Engineer | Detroit, MI +1 | '
           '<a href="https://ally.wd1.myworkdayjobs.com/en-US/ally/job/Detroit-MI/Cloud-Engineer_R1"><img src="x" alt="Apply"/></a> | 2d |')
    monkeypatch.setattr(sources, "get", lambda url: "| Company | Position |\n|---|---|\n" + row)
    (found,) = sources.from_table("https://x")
    assert (found["company"], found["title"], places.tier_of(found["locations"][0])) == ("Ally Bank", "Cloud Engineer", "Detroit area")


# --- duplicates

ROCKET_URL = "https://quickenloans.wd5.myworkdayjobs.com/rocket_careers/job/Detroit-MI/Software-Engineer-I_R-083858"


def test_same_job_from_three_sources_is_one():
    copies = [
        job("Software Engineer 1", company="Rocket Companies", url=ROCKET_URL),
        job("Software Engineer I", company="Rocket Companies, Inc.", url=ROCKET_URL.replace(".com/", ".com/en-US/") + "-1?source=x", source="employer site"),
        job("New Grad 2027: Software Engineer I", company="Rocket", url="https://go.vansh.nyc/abc"),
    ]
    kept = ja.unique(copies)
    assert len(kept) == 1 and kept[0]["source"] == "employer site"


def test_separate_openings_are_kept_but_share_a_message():
    pair = [job(url="https://boards.greenhouse.io/acme/jobs/1111111"), job(url="https://boards.greenhouse.io/acme/jobs/2222222")]
    assert len(ja.unique(pair)) == 2
    grouped = ja.group_similar([scoring.evaluate(item, CONFIG) for item in pair])
    assert len(grouped) == 1 and "1 more opening" in ja.format_job(grouped[0]) and "2222222" in ja.format_job(grouped[0])


def test_same_title_in_another_city_is_a_different_job():
    pair = [job(where=["Detroit, MI"], url="https://go.vansh.nyc/a"), job(where=["Lansing, MI"], url="https://go.vansh.nyc/b")]
    assert len(ja.unique(pair)) == 2


def test_jobs_sent_by_the_old_version_stay_sent():
    old = {"dow-chemical-company-associate-software-engineer-houston-tx": NOW}
    dow = job("Associate Software Engineer", ["Houston, TX", "Midland, MI"], company="Dow Chemical Company")
    assert ja.already_seen(dow, old)


def test_old_alert_is_not_repeated_from_the_employer_site():
    link = "https://dow.wd1.myworkdayjobs.com/ExternalCareers/job/Midland-MI-USA/Associate-Software-Engineer_R2069479"
    old = {"dow-chemical-company-associate-software-engineer-houston-tx": NOW}
    copies = [job("Associate Software Engineer", ["Houston, TX", "Midland, MI"], company="Dow Chemical Company", url=link),
              job("Associate Software Engineer", ["Midland, MI"], company="Dow", url=link, source="employer site")]
    (kept,) = ja.unique(copies)
    assert kept["company"] == "Dow" and ja.already_seen(kept, old)


def test_remembered_jobs_and_new_openings():
    seen = {}
    ja.remember(job(company="Rocket", url=ROCKET_URL), seen, NOW)
    assert ja.already_seen(job(company="Rocket", url=ROCKET_URL + "-2"), seen)
    assert ja.already_seen(job(company="Rocket Companies", url="https://go.vansh.nyc/zz"), seen)
    assert not ja.already_seen(job(company="Rocket", url=ROCKET_URL.replace("083858", "099999")), seen)


# --- whole run

def run(monkeypatch, tmp_path, jobs, sender):
    monkeypatch.setattr(ja, "SEEN_FILE", tmp_path / "seen.json")
    monkeypatch.setattr(ja, "collect", lambda config: ([dict(item) for item in jobs], {"test": jobs}))
    monkeypatch.setattr(sources, "add_details", lambda item: item.update(closed="gone" in item["url"]) or False)
    monkeypatch.setattr(ja, "send", sender)
    monkeypatch.setattr(ja.time, "time", lambda: NOW)
    monkeypatch.setattr(ja.time, "sleep", lambda s: None)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "x")
    monkeypatch.setattr(sys, "argv", ["job_alerts.py"])
    return ja.main()


def test_sends_once(monkeypatch, tmp_path):
    sent = []
    for _ in range(2):
        assert run(monkeypatch, tmp_path, [job()], lambda hook, text: sent.append(text)) == 0
    assert len(sent) == 1


def test_failed_send_is_not_remembered(monkeypatch, tmp_path):
    def down(hook, text):
        raise RuntimeError("down")
    with pytest.raises(RuntimeError):
        run(monkeypatch, tmp_path, [job()], down)
    assert json.loads((tmp_path / "seen.json").read_text()) == {}


def test_closed_jobs_and_job_board_reposts_are_not_sent(monkeypatch, tmp_path):
    sent = []
    run(monkeypatch, tmp_path, [job(url="https://example.com/gone/12345"), job("Python Developer", url="https://www.indeed.com/viewjob/99999")],
        lambda hook, text: sent.append(text))
    assert sent == []


def test_message_says_whether_it_was_confirmed_open():
    result = score()
    assert "Not confirmed open" in ja.format_job(result)
    assert "Confirmed open on the employer's site" in ja.format_job({**result, "confirmed": True})


@pytest.mark.parametrize("page, closed", [
    ("<h2>This job has expired</h2>", True), ("<p>This position has been filled.</p>", True),
    ("<p>The page you are looking for doesn't exist.</p>", True), ("<h1>Software Engineer</h1><button>Apply now</button>", False)])
def test_closed_pages(monkeypatch, page, closed):
    monkeypatch.setattr(sources, "get", lambda url: page + '<script>{"msg": "This job has expired"}</script>')
    item = job()
    assert sources.read_page(item) is False and item["closed"] is closed


def test_stops_asking_a_site_that_says_too_many_requests(monkeypatch):
    asked = []

    def refuse(request, timeout):
        asked.append(request.full_url)
        raise sources.urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)
    monkeypatch.setattr(sources, "stopped", set())
    monkeypatch.setattr(sources.urllib.request, "urlopen", refuse)
    for tenant in ("one", "two", "three"):
        with pytest.raises(sources.AskedToStop):
            sources.get(f"https://{tenant}.wd5.myworkdayjobs.com/x")
    assert len(asked) == 1


def test_refused_details_still_send_a_preliminary_alert(monkeypatch, tmp_path):
    def refuse(item):
        raise sources.AskedToStop("wd5")
    sent = []
    run(monkeypatch, tmp_path, [], lambda hook, text: None)
    monkeypatch.setattr(sources, "add_details", refuse)
    seen, tries = {}, []
    for _ in range(3):  # an ordinary match waits two runs, then goes out unchecked
        matches = ja.find_matches([job(where=["Columbus, OH"])], CONFIG, seen, NOW)
        tries.append(len(matches))
    assert tries == [0, 0, 1]
    assert len(ja.find_matches([job()], CONFIG, {}, NOW)) == 1  # a strong Detroit match doesn't wait
    assert len(matches) == 1 and "Not confirmed open" in ja.format_job(matches[0])


# --- version 4: more titles, less noise, channels, reading ordinary pages

@pytest.mark.parametrize("title", ["Analytics Engineer 1", "Database Engineer", "Forward Deployed Engineer New Grad", "Technical Consultant",
    "Associate Sales Engineer", "Infrastructure Engineer I", "Consultant, Technology", "IT Programmer Analyst", "Digital Technology Development Program",
    "Implementation Consultant", "Application Support Analyst", "Database Administrator", "Software Engineer Trainee", "ETL Developer"])
def test_wider_titles(title):
    assert score(title)


@pytest.mark.parametrize("title", ["CMM Programmer", "CNC Programmer", "Associate Email Developer", "Controls Engineer", "PLC Programmer"])
def test_noise_is_gone(title):
    assert score(title) is None


def test_factory_automation_is_dropped_after_reading():
    filler = "<p>Work with our plant team to keep production running every day of the week.</p>" * 5
    assert score("Automation Engineer", text=filler + "<p>Program Allen-Bradley PLCs and HMIs</p>") is None
    assert score("Automation Engineer", text=filler + "<p>Write Python scripts to automate workflows</p>")
    assert score("Industrial Automation Engineer")["score"] < score("Automation Engineer")["score"]


FILL = "Build and test software applications in Python and SQL with our team every day.\n" * 4


@pytest.mark.parametrize("line, begins", [
    ("Graduating between December 2026 and June 2027", "2027"), ("Available to start in June 2027", "2027"),
    ("Start date: January 2027", "Starts before"), ("Applications accepted through January 15, 2027 for this program", None),
    ("We plan to double revenue in 2027", None), ("Must be available to start immediately", "Wants someone now")])
def test_timing(line, begins):
    said = scoring.timing(FILL + line, "Software Engineer", 2027)
    assert said is None if begins is None else said.startswith(begins)


def test_channels(monkeypatch):
    def where(*args, **kwargs):
        return scoring.channel(score(*args, **kwargs), CONFIG)
    assert where("Junior AI Engineer", ["Troy, MI"], postings.MAGNA) == "apply_now"
    assert where("Software Engineer I", ["Detroit, MI"]) == "apply_now"      # strong even before it's checked
    assert where("Software Engineer I", ["Columbus, OH"]) == "worth_a_look"  # not checked
    assert where("2027 Technology Development Program", ["Buffalo, NY"]) == "new_grad"
    assert where("Software Engineer", ["Detroit, MI"], postings.MAGNA + "<p>Must start immediately</p>") == "worth_a_look"
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "main")
    monkeypatch.setenv("DISCORD_WEBHOOK_APPLY_NOW", "now")
    monkeypatch.setenv("DISCORD_WEBHOOK_NEW_GRAD", "")  # GitHub gives an empty value for a missing secret
    assert [ja.webhook_for(name) for name in ja.CHANNELS] == ["now", "main", "main"]


def page(**extra):
    data = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Software Engineer 1",
            "description": postings.MAGNA.replace("<", "&lt;"), "validThrough": "2099-01-01",
            "baseSalary": {"@type": "MonetaryAmount", "value": {"minValue": 70000, "maxValue": "85000", "unitText": "YEAR"}}, **extra}
    return f'<html><script type="application/ld+json">{json.dumps(data)}</script><h1>Job</h1></html>'


def test_reads_the_job_data_inside_ordinary_pages(monkeypatch):
    monkeypatch.setattr(sources, "get", lambda url: page())
    item = job()
    assert sources.add_details(item) and not item["closed"]
    result = scoring.evaluate(item, CONFIG)
    assert not result["preliminary"] and result["salary"] == "$70,000–$85,000" and "Python" in result["matches"]


def test_expired_and_broken_page_data(monkeypatch):
    monkeypatch.setattr(sources, "get", lambda url: page(validThrough="2020-01-01"))
    item = job()
    sources.add_details(item)
    assert item["closed"]
    monkeypatch.setattr(sources, "get", lambda url: '<script type="application/ld+json">{oops</script>' + "[1]")
    assert sources.add_details(job()) is False
    monkeypatch.setattr(sources, "get", lambda url: page(baseSalary="70k", description=None, validThrough=None))
    assert sources.add_details(job()) is False
