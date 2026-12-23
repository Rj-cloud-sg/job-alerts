"""Score a job out of 100 against my resume, and explain the score.

    Role title       20   is this a software job, or something nearby?
    Actual duties    10   does the description talk about building software? *
    Experience       20   can someone graduating in June 2027 qualify?
    Skills           25   required skills count far more than preferred ones *
    Location         25   Detroit first (points are in config.json)

* needs a description. Without one those 35 points can't be judged, so the
  score is out of 65 and marked preliminary.
"""
from __future__ import annotations

import re

import places

TITLES = [  # first match wins
    (20, r"software (engineer|developer|development)|\b(backend|back.end|full.?stack|web|python|java|application|api)s?\b.*(engineer|developer|programmer)|\bsoftware\b.*(engineer|developer)|\bdeveloper\b|\bprogrammer\b|\bSDE\b"),
    (16, r"\b(ai|machine learning|ml|data|automation|integration|platform|cloud|devops|site reliability|sre)\b.*engineer|front.?end"),
    (15, r"(technology|software|\bIT\b).*(rotation|development program|leadership program|graduate program)|rotation.*(technology|software|\bIT\b)"),
    (13, r"solutions engineer|implementation (engineer|specialist)|\bqa\b|sdet|software (test|quality)|business intelligence|systems? engineer|technology (analyst|associate)|application (support|analyst)"),
    (8, r"(systems|data|business|technical|\bIT\b) analyst|support engineer|information (systems|technology)"),
]
NOT_SOFTWARE = r"\b(test|integration|quality|process|product|project|sales|field|network|hardware|wiring|controls?|safety|industrial)\b.*engineer"
SPECIALTY = (r"quantum|compiler|\bgpu\b|kernel|robotic|autonom|perception|radar|lidar|flight|avionics|guidance|cryptograph|"
             r"\bhpc\b|graphics|simulation|signal processing|\bsap\b|abap|cobol|mainframe|salesforce|servicenow|sharepoint|"
             r"\bcad\b|calibration|powertrain|autosar|semiconductor|photonic|human data")
ENTRY = r"new.?grad|graduate|entry.level|early.career|\bassociate\b|\bjunior\b|\bjr\b|\b(i|1)\b|rotation|trainee|campus|university"

# name -> pattern. Names that are also in config "my_skills" count as matches.
SKILLS = {
    "Python": r"\bpython\b", "SQL": r"\b(sql|postgres\w*|mysql|sql server|relational database\w*)\b",
    "JavaScript": r"\bjavascript\b", "Java": r"\bjava\b", "HTML/CSS": r"\b(html5?|css3?)\b",
    "REST APIs": r"\b(rest(ful)?\b|apis?\b|web services)", "FastAPI": r"\bfastapi\b", "SQLAlchemy": r"\bsqlalchemy\b",
    "Auth (JWT/OAuth)": r"\b(jwt|oauth2?)\b", "React": r"\breact(\.?js)?\b(?! (to|quickly))",
    "Automated testing": r"\b(unit test\w*|automated test\w*|integration tests?|pytest|test automation)\b",
    "Git": r"\b(git|github|gitlab|version control|source control)\b", "Docker": r"\b(docker|containeriz\w+|containers)\b",
    "Linux": r"\b(linux|unix)\b", "Workflow automation": r"\b(n8n|workflow automation)\b",
    "Data structures": r"\b(data structures?|algorithms?)\b", "OOP": r"\bobject.oriented\b",
    "Machine learning basics": r"\bmachine learning\b",
    "C#/.NET": r"(\bc#|\.net\b)", "C++": r"\bc\+\+", "Go": r"\bgolang\b|\bGo\b(?=,| or\b|\)|/)", "Rust": r"\bRust\b",
    "TypeScript": r"\btypescript\b", "Angular": r"\bangular\b", "AWS": r"\b(aws|amazon web services)\b",
    "Azure": r"\bazure\b", "Google Cloud": r"\b(gcp|google cloud)\b", "Kubernetes": r"\b(kubernetes|openshift)\b",
    "Terraform": r"\bterraform\b", "CI/CD": r"\b(ci/cd|continuous integration|jenkins)\b", "Spark": r"\b(spark|databricks)\b",
    "Snowflake": r"\bsnowflake\b", "Power BI/Tableau": r"\b(power bi|tableau)\b", "Spring": r"\bspring( boot)?\b",
    "Kotlin/Swift": r"\b(kotlin|swift)\b", "MATLAB": r"\bmatlab\b", "SAP/ABAP": r"\b(sap|abap)\b", "COBOL": r"\bcobol\b",
    "Salesforce": r"\bsalesforce\b", "PyTorch/TensorFlow": r"\b(pytorch|tensorflow)\b", "Embedded": r"\b(embedded|firmware|rtos)\b",
}
CASE_SENSITIVE = {"Go", "Rust"}

DUTIES = [r"(develop|build|design|write|implement|maintain|create)\w*\b.{0,60}\b(software|applications?|code|services|apis?|features|programs|systems)",
          r"code reviews?|review code", r"\b(debug|troubleshoot|fix)\w*", r"\b(unit|integration|automated)? ?test(s|ing)?\b", r"\bapis?\b|databases?|backend|full.?stack"]

HEAD_PREFERRED = r"prefer|nice to have|bonus|desired|set yourself apart|would be (nice|great)|ideal|even better|plus(es)?$|beneficial"
HEAD_REQUIRED = r"required|requirement|minimum|basic qual|qualification|must have|what you.ll need|need to have|you.ll have|you have|you bring|who you are|about you|technical skills|skills needed|experience$|your skills|looking for"
HEAD_DUTIES = r"responsibilit|what you.ll (do|be)|in this role|the role|you will|duties|job description|position summary|ways you.ll contribute"
HEAD_END = r"benefit|what (we|you.ll) (offer|get)|equal (employment )?opportunity|about (us|the company)|why |our culture|perks|compensation|additional information|disclosure|what .{2,25} offers"
LINE_PREFERRED = r"\b(is a plus|are a plus|a plus\b|preferred|nice to have|beneficial|desirable|bonus)\b"
LINE_REQUIRED = r"\b(is required|are required|required:|must have|must be)\b"
ANY_OF = r"\b(or|such as|like|one or more|at least one|e\.g\.|including|some of)\b"


def sections(description: str):
    """Yield (kind, line), where kind is required, preferred, duties or other."""
    kind = "other"
    for line in description.split("\n"):
        low = line.lower().strip(" :…*")
        is_heading = len(low) <= 60 and not low.endswith(".") and len(low.split()) <= 9 and "," not in low
        if is_heading:
            for name, rx in (("other", HEAD_END), ("preferred", HEAD_PREFERRED), ("required", HEAD_REQUIRED), ("duties", HEAD_DUTIES)):
                if re.search(rx, low):
                    kind = name
                    break
        here = kind
        if kind != "other":
            if re.search(LINE_PREFERRED, low):
                here = "preferred"
            elif re.search(LINE_REQUIRED, low):
                here = "required"
        yield here, line


def find_skills(line: str) -> list[str]:
    return [name for name, rx in SKILLS.items()
            if re.search(rx, line, 0 if name in CASE_SENSITIVE else re.I)]


YEARS = re.compile(r"(?<![\d$.])(\d{1,2})\s*(?:\+|(?:-|–|—|to)\s*(\d{1,2}))?\s*\+?\s*(?:years?|yrs?)\b(?! of age| old)", re.I)


def experience(lines: list[tuple[str, str]]) -> tuple[int | None, str | None]:
    """Years required: (number, wording). Preferred years don't count."""
    found = []
    for kind, line in lines:
        if kind == "preferred" and not re.search(r"bachelor", line, re.I):
            continue
        if kind == "other" and re.search(r"\b(our|we)\b", line, re.I):
            continue
        low = line.lower()
        if re.search(r"recent (college )?graduates?|new grad|no (prior )?experience (is )?(required|necessary)", low):
            return 0, "Recent graduates welcome"
        if "experience" not in low and "background" not in low:
            continue
        if re.search(r"in lieu of|instead of a degree|or equivalent experience", low):
            continue
        for match in YEARS.finditer(line):
            low_end = int(match.group(1))
            if low_end <= 15:
                found.append((low_end, re.sub(r"\s+", " ", match.group(0)).strip()))
    if not found:
        return None, None
    if any(years == 0 for years, _ in found):
        return min(found)
    return max(found)


def salary(description: str) -> str | None:
    match = re.search(r"\$\s?(\d{2,3}(?:,\d{3})(?:\.\d+)?|\d{2,3}(?:\.\d{1,2})?[kK]?)\s*(?:USD)?\s*(?:-|–|—|to|and)\s*\$?\s?"
                      r"(\d{2,3}(?:,\d{3})(?:\.\d+)?|\d{2,3}(?:\.\d{1,2})?[kK]?)", description)
    if not match:
        return None
    low, high = (re.sub(r"\.00?$", "", value) for value in match.groups())
    is_big = "," in high or high.lower().endswith("k")
    around = description[max(0, match.start() - 80): match.end() + 40].lower()
    if not is_big and not re.search(r"hour|/hr|hourly", around):
        return None  # probably not pay
    return f"${low}–${high}" + ("" if is_big else "/hr")


def gaps_and_flags(lines: list[tuple[str, str]], description: str, grad_year: int) -> list[str]:
    gaps = []
    required = "\n".join(line for kind, line in lines if kind in ("required", "other", "duties"))
    for line in required.split("\n"):
        if re.search(r"master.?s|ph\.?d", line, re.I) and re.search(r"degree", line, re.I) \
                and not re.search(r"bachelor|b\.?s\.?\b|undergrad|prefer", line, re.I):
            gaps.append("Master's degree required")
            break
    if match := re.search(r"gpa[^.\n]{0,25}?([23]\.\d+)|([23]\.\d+)[^.\n]{0,20}gpa", description, re.I):
        gaps.append(f"Minimum GPA listed: {match.group(1) or match.group(2)}")
    for line in description.split("\n"):
        years = [int(year) for year in re.findall(r"\b(20[2-3]\d)\b", line)]
        if years and re.search(r"graduat", line, re.I):
            later = re.search(r"(or|and) (later|beyond|after)", line, re.I)
            if min(years) > grad_year or (max(years) < grad_year and not later):
                gaps.append(f"Graduation window doesn't fit: {line[:70]}")
                break
    if re.search(r"immediate(ly)? (start|available)|start immediately|available immediately", description, re.I):
        gaps.append("Wants an immediate start")
    if re.search(r"(security )?clearance", required, re.I):
        gaps.append("Mentions a security clearance")
    elif re.search(r"u\.?s\.? citizen(ship)?\b.{0,80}(required|must|proof)|must be a u\.?s\.? citizen", description, re.I | re.S):
        gaps.append("U.S. citizenship required")
    return gaps


def title_points(title: str) -> tuple[int, str | None]:
    special = re.search(SPECIALTY, title, re.I)
    points = next((pts for pts, rx in TITLES if re.search(rx, title, re.I)), 0)
    if points and re.search(NOT_SOFTWARE, title, re.I) and not re.search(r"software|automation", title, re.I):
        points = min(points, 6)
    if points and special:
        return min(points, 7), special.group(0)
    return points, None


def evaluate(job: dict, config: dict) -> dict | None:
    """Return the job with its score and reasons, or None if it isn't a match at all."""
    title = job["title"]
    if job.get("closed") or re.search(config["exclude_title"], title, re.I):
        return None
    tier, ordered = places.best(job["locations"])
    role, special = title_points(title)
    if not tier or not role:
        return None

    out = {**job, "tier": tier, "locations": ordered, "matches": [], "gaps": [], "required_years": None, "preliminary": True}
    location = config["tiers"][tier]["points"]
    entry_title = bool(re.search(ENTRY, title, re.I)) or job["source"] == "new-grad feed"
    if special:
        out["gaps"].append(f"Specialized area: {special}")

    text = job.get("description")
    if not text or len(text) < 200:
        out.update(score=role + (16 if entry_title else 10) + location, max_score=65)
        return out

    lines = list(sections(text))
    mine = set(config["my_skills"])

    years, wording = experience(lines)
    if years is not None and years >= 4:
        return None
    level = {None: 16 if entry_title else 12, 0: 20, 1: 17, 2: 9, 3: 3}[years]
    out["required_years"] = wording
    if years is not None and years >= 2:
        out["gaps"].append(f"Asks for {wording} of experience")

    duties = min(10, 2 * sum(bool(re.search(rx, text, re.I)) for rx in DUTIES))

    # Each line that names skills is one requirement. "Java, C++ or Python" is met by any one.
    got = total = 0.0
    matched, missing, missing_preferred = [], [], []
    for kind, line in lines:
        names = find_skills(line)
        if not names or kind == "other":
            continue
        have = [name for name in names if name in mine]
        lack = [name for name in names if name not in mine]
        weight = {"required": 1.0, "duties": 0.5, "preferred": 0.25}[kind]
        any_of = bool(re.search(ANY_OF, line, re.I))
        got += weight * (1.0 if have and any_of else len(have) / len(names))
        total += weight
        matched += have
        if kind == "required" and not (have and any_of):
            missing += lack
        elif kind == "preferred":
            missing_preferred += lack
    skills = round(25 * (got + 0.5) / (total + 1))  # starts neutral; more evidence moves it
    matched = [name for name in config["my_skills"] if name in matched]  # my strongest first
    missing = [name for name in dict.fromkeys(missing)]
    if missing:
        out["gaps"].append("Required, not on resume: " + ", ".join(missing[:4]))
    elif missing_preferred:
        out["gaps"].append("Preferred only: " + ", ".join(list(dict.fromkeys(missing_preferred))[:3]))

    hard = gaps_and_flags(lines, text, config["graduation_year"])
    if any(gap.startswith(("Master's", "Graduation window")) for gap in hard):
        level = min(level, 3)
    out["gaps"] = hard + out["gaps"]
    out["matches"] = matched[:7]
    out["salary"] = job.get("salary") or salary(text)
    out.update(score=role + duties + level + skills + location, max_score=100, preliminary=False)
    return out


def percent(job: dict) -> float:
    return 100 * job["score"] / job["max_score"]


def good_enough(job: dict, config: dict) -> bool:
    return percent(job) >= config["tiers"][job["tier"]]["min_percent"]
