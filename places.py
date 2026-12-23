"""Work out which area a job is in from messy location text."""
from __future__ import annotations

import re

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
CODES = {name.lower(): code for code, name in STATES.items()}

# Counted only when the state is Michigan, so Troy, NY or Pontiac, IL never match.
DETROIT_AREA = {
    "allen park", "ann arbor", "auburn hills", "belleville", "berkley", "birmingham", "bloomfield",
    "bloomfield hills", "brighton", "canton", "chesterfield", "clinton township", "commerce township",
    "dearborn", "dearborn heights", "detroit", "farmington", "farmington hills", "ferndale", "flat rock",
    "fraser", "grosse pointe", "hamtramck", "hazel park", "highland park", "inkster", "lake orion", "lincoln park",
    "livonia", "macomb", "madison heights", "milford", "milford charter twp", "mount clemens", "mt clemens",
    "new hudson", "northville", "novi", "oak park", "orion", "plymouth", "pontiac", "redford", "river rouge",
    "rochester", "rochester hills", "romulus", "roseville", "royal oak", "saline", "shelby township",
    "south lyon", "southfield", "southgate", "st. clair shores", "sterling heights", "taylor", "trenton",
    "troy", "utica", "van buren township", "walled lake", "warren", "waterford", "waterford twp", "wayne",
    "west bloomfield", "westland", "wixom", "wyandotte", "ypsilanti",
}
NEIGHBORS = {"OH", "IL", "IN", "WI"}
SOUTH = {"TX", "GA", "NC", "SC", "TN", "FL", "AL", "VA", "KY", "LA", "AR", "MS"}
ORDER = ["Detroit area", "Michigan", "Midwest neighbor", "South", "Nationwide"]

ALIASES = {"nyc": ("New York", "NY"), "sf": ("San Francisco", "CA"), "south sf": ("South San Francisco", "CA"),
           "la": ("Los Angeles", "CA")}
# "IN" and "IL" also mean India and Israel in some feeds.
NOT_US = re.compile(
    r"\b(india|israel|canada|uk|united kingdom|ireland|germany|france|mexico|poland|spain|italy|japan|china|"
    r"singapore|australia|brazil|netherlands|romania|turkey|türkiye|karnataka|bengaluru|bangalore|hyderabad|telangana|"
    r"pune|maharashtra|chennai|tamil nadu|mumbai|delhi|gurgaon|gurugram|noida|haryana|kerala|tel aviv|haifa|"
    r"herzliya|jerusalem)\b", re.I)


def from_slug(slug: str) -> str:
    """'Battle-Creek-Michigan-US' -> 'Battle Creek, MI'; 'Lansing-MI' -> 'Lansing, MI'."""
    text = re.sub(r"[-,\s]+", " ", slug).strip()
    text = re.sub(r"\s(US|USA|United States( of America)?)$", "", text)
    for code, name in STATES.items():
        match = re.fullmatch(rf"(.+?)\s(?:{code}|{name})(?:\s.*)?", text)
        if match:
            return f"{match.group(1)}, {code}"
    return text


def parse(location: str) -> tuple[str, str | None]:
    """Return (city, state code). The state is None when it isn't a known US state."""
    text = re.sub(r"\s+", " ", re.sub(r"\s\+\d+$", "", location.strip()))  # "Detroit, MI +2"
    if text.lower() in ALIASES:
        return ALIASES[text.lower()]
    if text.lower() in CODES:
        return "", CODES[text.lower()]
    if NOT_US.search(text) and not re.search(r"united states|\bUSA?\b", text):
        return text, None
    parts = [part.strip() for part in re.split(r",|\s[-–|]\s|\(|\)", text) if part.strip()]
    for index, part in enumerate(parts):
        code = part if part in STATES else CODES.get(part.lower())
        if code and index > 0:
            return parts[index - 1], code
    if parts and parts[0].lower() in CODES:  # "Michigan, United States"
        return "", CODES[parts[0].lower()]
    return text, None


def is_us_remote(location: str) -> bool:
    if NOT_US.search(location):
        return False
    return bool(re.search(r"\bremote\b", location, re.I)) or location.strip().lower() in {
        "united states", "us", "usa", "united states of america", "multiple locations, united states"}


def tier_of(location: str) -> str | None:
    city, state = parse(location)
    if state == "MI":
        return "Detroit area" if city.lower() in DETROIT_AREA else "Michigan"
    if state in NEIGHBORS:
        return "Midwest neighbor"
    if state in SOUTH:
        return "South"
    if state or is_us_remote(location):
        return "Nationwide"
    return None


def best(locations: list[str]) -> tuple[str | None, list[str]]:
    """Check every location. Return the best area, and locations sorted best first."""
    locations = [place for place in locations if place and place.strip()]
    if sum(place.strip().lower() in CODES for place in locations) >= 10:
        return "Nationwide", ["Remote (most US states)"]  # a list of states means remote
    ranked = [(ORDER.index(tier), i, place) for i, place in enumerate(locations) if (tier := tier_of(place))]
    if not ranked:
        return None, locations
    ranked.sort()
    first = [place for _, _, place in ranked]
    return ORDER[ranked[0][0]], first + [place for place in locations if place not in first]
