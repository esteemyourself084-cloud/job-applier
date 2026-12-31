"""Where a job is and what it pays, checked against your location rules.

config.toml example:

  [[location_rules]]          # first rule that matches the job's location wins
  name = "home"
  places = ["Peterborough", "remote-uk"]
  min_salary_gbp = 0

  [[location_rules]]
  name = "uk"
  places = ["uk"]
  min_salary_gbp = 40000

  [[location_rules]]
  name = "gulf"
  places = ["Saudi Arabia", "United Arab Emirates", "Qatar", "Kuwait", "Bahrain", "Oman"]
  min_salary_gbp = 30000

Place names are matched against the job's location text; "uk", "remote-uk", "gulf"
and "middle-east" are built-in groups. Jobs that match no rule are skipped.
"""
from __future__ import annotations

import re

UK_WORDS = ["united kingdom", "uk", "u.k.", "great britain", "gb", "gbr", "england", "scotland", "wales",
            "northern ireland", "britain"]
UK_CITIES = ["london", "manchester", "birmingham", "leeds", "glasgow", "edinburgh", "bristol", "liverpool",
             "sheffield", "newcastle", "nottingham", "leicester", "cambridge", "oxford", "reading", "milton keynes",
             "peterborough", "norwich", "coventry", "cardiff", "belfast", "brighton", "southampton", "york",
             "huntingdon", "stamford", "bedford", "northampton", "corby", "kettering", "ipswich", "lincoln",
             "luton", "watford", "slough", "swindon", "bath", "exeter", "plymouth", "derby", "stoke",
             "wolverhampton", "aberdeen", "dundee", "chelmsford", "colchester", "guildford", "basingstoke"]

COUNTRIES = {  # country -> extra words/cities that identify it
    "Saudi Arabia": ["saudi", "ksa", "riyadh", "jeddah", "jedda", "dammam", "khobar", "dhahran", "mecca", "makkah",
                     "medina", "madinah", "neom", "tabuk"],
    "United Arab Emirates": ["uae", "emirates", "dubai", "abu dhabi", "sharjah", "ajman", "al ain"],
    "Qatar": ["qatar", "doha"],
    "Kuwait": ["kuwait"],
    "Bahrain": ["bahrain", "manama"],
    "Oman": ["oman", "muscat"],
    "Egypt": ["egypt", "cairo", "alexandria", "giza", "new cairo", "6th of october", "smart village"],
    "Jordan": ["jordan", "amman"],
    "Lebanon": ["lebanon", "beirut"],
    "Iraq": ["iraq", "baghdad", "erbil"],
    "Palestine": ["palestine", "ramallah"],
    "Morocco": ["morocco", "casablanca", "rabat", "marrakech", "tangier"],
    "Tunisia": ["tunisia", "tunis"],
    "Algeria": ["algeria", "algiers"],
    "Libya": ["libya", "tripoli"],
    "Turkey": ["turkey", "türkiye", "turkiye", "istanbul", "ankara", "izmir"],
    "Malaysia": ["malaysia", "kuala lumpur", "penang", "cyberjaya", "johor"],
    "Indonesia": ["indonesia", "jakarta", "bandung", "surabaya"],
    "Pakistan": ["pakistan", "karachi", "lahore", "islamabad"],
    "Bangladesh": ["bangladesh", "dhaka"],
    "Azerbaijan": ["azerbaijan", "baku"],
    "Kazakhstan": ["kazakhstan", "almaty", "astana"],
    "Uzbekistan": ["uzbekistan", "tashkent"],
    "Brunei": ["brunei"],
    "Maldives": ["maldives", "malé"],
    "Senegal": ["senegal", "dakar"],
    "Nigeria": ["nigeria", "lagos", "abuja"],
}
# Anything here marks the job as being in some other country (so "Remote - US" is not remote-UK).
OTHER_PLACES = ["us", "usa", "u.s.", "united states", "america", "canada", "mexico", "brazil", "argentina",
                "germany", "france", "spain", "portugal", "italy", "netherlands", "belgium", "ireland", "poland",
                "sweden", "norway", "denmark", "finland", "switzerland", "austria", "czech", "romania", "greece",
                "india", "china", "japan", "singapore", "australia", "new zealand", "south africa", "israel",
                "philippines", "vietnam", "korea", "berlin", "paris", "madrid", "amsterdam", "dublin", "new york",
                "san francisco", "toronto", "bangalore", "bengaluru", "sydney", "lisbon", "warsaw", "munich"]
# Places abroad whose names contain a UK one ("York", "England", "Wales").
NOT_UK = ["new york", "new england", "new south wales"]
# US and Canadian towns share names with UK ones, so "Cambridge, MA" and "London, Ontario" are read as abroad.
# New York and Washington are left out of the full names because adverts list them as cities: "London, New York".
US_CODES = ("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND "
            "OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC AB BC MB NB NS ON QC SK").split()
US_NAMES = ["alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware", "florida",
            "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
            "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri", "montana", "nebraska",
            "nevada", "new hampshire", "new jersey", "new mexico", "north carolina", "north dakota", "ohio",
            "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota", "tennessee",
            "texas", "utah", "vermont", "virginia", "west virginia", "wisconsin", "wyoming", "ontario",
            "british columbia", "alberta", "quebec", "nova scotia", "usa", "us", "united states"]
US_TOWN = re.compile(r"[^,;/|()]+,\s*(?:(?:" + "|".join(US_CODES) + r")|(?i:" + "|".join(US_NAMES) + r"))(?![A-Za-z])")
GROUPS = {
    "gulf": ["Saudi Arabia", "United Arab Emirates", "Qatar", "Kuwait", "Bahrain", "Oman"],
    "middle-east": ["Saudi Arabia", "United Arab Emirates", "Qatar", "Kuwait", "Bahrain", "Oman", "Egypt", "Jordan",
                    "Lebanon", "Iraq", "Palestine", "Turkey"],
}

# Rough conversion to GBP; override in config [fx].
FX = {"GBP": 1.0, "USD": 0.79, "EUR": 0.85, "SAR": 0.21, "AED": 0.215, "QAR": 0.217, "KWD": 2.57,
      "BHD": 2.1, "OMR": 2.05, "EGP": 0.016, "JOD": 1.11, "TRY": 0.023, "MYR": 0.17, "IDR": 0.00005,
      "PKR": 0.0028, "MAD": 0.079, "CAD": 0.57, "AUD": 0.52}
SYMBOLS = [("£", "GBP"), ("€", "EUR"), ("us$", "USD"), ("$", "USD"), ("sar", "SAR"), ("sr", "SAR"),
           ("aed", "AED"), ("dhs", "AED"), ("qar", "QAR"), ("kwd", "KWD"), ("bhd", "BHD"), ("omr", "OMR"),
           ("egp", "EGP"), ("e£", "EGP"), ("le", "EGP"), ("jod", "JOD"), ("try", "TRY"), ("₺", "TRY"),
           ("myr", "MYR"), ("rm", "MYR"), ("idr", "IDR"), ("pkr", "PKR"), ("mad", "MAD"), ("gbp", "GBP"),
           ("usd", "USD"), ("eur", "EUR"), ("cad", "CAD"), ("aud", "AUD")]


def _has(text: str, word: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", text) is not None


def countries_in(location: str) -> list[str]:
    t = (location or "").lower()
    found = [c for c, words in COUNTRIES.items() if _has(t, c.lower()) or any(_has(t, w) for w in words)]
    uk_text = US_TOWN.sub(" ", location or "").lower()
    for place in NOT_UK:
        uk_text = uk_text.replace(place, " ")
    if any(_has(uk_text, w) for w in UK_WORDS + UK_CITIES):
        found.append("United Kingdom")
    if any(_has(t, w) for w in OTHER_PLACES + NOT_UK) or US_TOWN.search(location or ""):
        found.append("Other")
    return found


def is_remote(location: str) -> bool:
    return bool(re.search(r"remote|work from home|wfh|anywhere|home[- ]based", location or "", re.I))


def _place_matches(place: str, job, countries: list[str]) -> bool:
    p = place.strip().lower()
    loc = (job.location or "").lower()
    uk = "United Kingdom" in countries or job.source in ("adzuna", "reed") or \
        (not countries and job.source == "web" and ".uk" in (job.url or ""))
    if p == "uk":
        return uk
    if p == "remote-uk":
        return is_remote(loc) and (uk or not countries)
    if p == "remote":
        return is_remote(loc)
    if p in GROUPS:
        return any(c in countries for c in GROUPS[p])
    if p.title() in COUNTRIES or p in (c.lower() for c in COUNTRIES):
        return any(c.lower() == p for c in countries)
    return _has(loc, p)


def rule_for(job, rules: list[dict]) -> dict | None:
    countries = countries_in(job.location)
    for r in rules:
        if any(_place_matches(pl, job, countries) for pl in r.get("places", [])):
            return r
    return None


NUM = r"(\d[\d,]*(?:\.\d+)?)\s*([km])?"


def parse_salary(text: str, fx: dict | None = None, default_currency: str = "GBP") -> float | None:
    """Best-guess yearly pay in GBP from text like '£40,000–£50,000', 'SAR 25k/month', '£450 per day'.
    Uses the top of a range. Returns None if no pay is stated."""
    if not text:
        return None
    rates = {**FX, **(fx or {})}
    t = text.lower().replace("–", "-").replace("—", "-")
    best = None
    for m in re.finditer(r"(?:(£|€|e£|us\$|\$|\b(?:sar|sr|aed|dhs|qar|kwd|bhd|omr|egp|le|jod|try|myr|rm|idr|pkr|mad|gbp|usd|eur|cad|aud)\b)\s*)?"
                         + NUM + r"(?:\s*(?:-|to)\s*(?:£|€|\$|[a-z]{2,3}\s*)?" + NUM + r")?"
                         r"(\s*(?:sar|aed|qar|kwd|bhd|omr|egp|jod|myr|pkr|gbp|usd|eur)\b)?"
                         r"([^.\n]{0,25})", t):
        sym = m.group(1) or (m.group(6) or "").strip()
        if not sym:
            continue
        cur = next((c for s, c in SYMBOLS if s == sym), default_currency)
        vals = []
        for num, suf in ((m.group(2), m.group(3)), (m.group(4), m.group(5))):
            if not num:
                continue
            v = float(num.replace(",", ""))
            v *= 1000 if suf == "k" else 1_000_000 if suf == "m" else 1
            vals.append(v)
        if not vals:
            continue
        v = max(vals)
        tail = (m.group(7) or "")
        if re.search(r"hour|/hr|p\.?h\b|ph\b", tail):
            v *= 1950
        elif re.search(r"day|/d\b|p\.?d\b|daily", tail):
            v *= 230
        elif re.search(r"month|/mo|p\.?m\b|monthly|pcm", tail):
            v *= 12
        elif re.search(r"week|/wk|p\.?w\b", tail):
            v *= 52
        elif v < 1000 and cur == "GBP":
            continue  # bare small number with no period: not a salary
        g = v * rates.get(cur, 1.0)
        if g < 3000 and cur != "EGP" and cur != "PKR":  # implausibly low -> probably not pay
            continue
        best = g if best is None else max(best, g)
    return best


def check(job, cfg) -> tuple[bool, str]:
    """Is this job somewhere you'd work, at pay you'd accept?"""
    rules = cfg.get("location_rules") or []
    if not rules:
        return True, ""
    r = rule_for(job, rules)
    if not r:
        return False, f"location '{job.location or '?'}' not in your location rules"
    floor = float(r.get("min_salary_gbp", 0) or 0)
    if floor <= 0:
        return True, ""
    pay = parse_salary(job.salary, cfg.get("fx")) or parse_salary(job.description[:6000], cfg.get("fx"))
    if pay is None:
        if cfg.get("salary.unknown", "allow") == "skip":
            return False, f"{r.get('name', 'this area')} needs £{floor:,.0f}+ and no pay is stated"
        return True, f"pay not stated; must be at least £{floor:,.0f}/yr equivalent ({r.get('name', '')})"
    if pay < floor:
        return False, f"pay ≈ £{pay:,.0f}/yr is below your £{floor:,.0f} minimum for {r.get('name', 'this area')}"
    return True, ""
