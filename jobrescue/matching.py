"""Track assignment, hard filters, and the pay / experience parsers. Pure functions."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional, Union

from .models import FilterResult, Filters, Job, JobPosting, PayRange, Profile, Track

AnyJob = Union[JobPosting, Job]
NO_TRACK_REASON = "no role matches this title"

# ----------------------------------------------------------------------------
# Words
# ----------------------------------------------------------------------------

_SPELLINGS = [
    (re.compile(r"\bback[\s-]end\b"), "backend"),
    (re.compile(r"\bfront[\s-]end\b"), "frontend"),
    (re.compile(r"\bfull[\s-]stack\b"), "fullstack"),
    (re.compile(r"\bdev[\s-]?(sec)?[\s-]?ops\b"), r"dev\1ops"),
    (re.compile(r"\b(sde|swe)[\s-]*(\d)\b"), r"\1 \2"),
]
_ROMAN = {"ii": "2", "iii": "3", "iv": "4"}


def _plain(value: str) -> str:
    """Lower case, no accents."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _words(value: str) -> str:
    """Normalised words with single spaces around each, so `in` respects word boundaries."""
    value = _plain(value)
    for pattern, replacement in _SPELLINGS:
        value = pattern.sub(replacement, value)
    tokens = (t.rstrip(".") for t in re.findall(r"[^\W_](?:[\w+#.]*[\w+#])?|\.[^\W_]\w*", value))
    return " " + " ".join(_ROMAN.get(t, t) for t in tokens if t) + " "


def _squeeze(value: str) -> str:
    """Single spaces and newlines, so the patterns below stay fast on any page text."""
    return re.sub(r"[^\S\n]+", " ", re.sub(r"\s*\n\s*", "\n", re.sub(r"[^\S\n]+", " ", value)))


def _hits(haystack: str, phrases: Iterable[str]) -> list[str]:
    """The phrases (normalised, distinct) found as whole words in an already normalised text."""
    found = {}
    for phrase in phrases:
        needle = _words(phrase)
        if needle.strip() and needle in haystack:
            found[needle.strip()] = None
    return list(found)


# ----------------------------------------------------------------------------
# Tracks
# ----------------------------------------------------------------------------


def assign_track(job: AnyJob, tracks: list[Track]) -> tuple[Optional[int], float]:
    """The track whose keywords fit the title best, and a comparable match strength.

    More keyword hits win; the total length of the hits breaks ties, so "platform
    engineer" beats "engineer". The first track wins an exact tie.
    """
    title = _words(job.title)
    best_id: Optional[int] = None
    best = 0.0
    for track in tracks:
        hits = _hits(title, track.title_keywords)
        if not hits or _hits(title, track.exclude_keywords):
            continue
        strength = len(hits) + min(sum(map(len, hits)), 999) / 1000
        if strength > best:
            best_id, best = track.id, strength
    return best_id, best


# ----------------------------------------------------------------------------
# Places
# ----------------------------------------------------------------------------

# Spellings of one place. The first is the canonical name.
_CITY_NAMES = {
    "india": [
        ["bengaluru", "bangalore", "bengalooru", "blr"], ["mumbai", "bombay", "navi mumbai", "thane"],
        ["delhi", "new delhi"], ["gurugram", "gurgaon"], ["noida", "greater noida"], ["faridabad"], ["ghaziabad"],
        ["hyderabad", "secunderabad"], ["chennai", "madras"], ["kolkata", "calcutta"], ["pune", "poona"],
        ["kochi", "cochin"], ["thiruvananthapuram", "trivandrum"], ["ahmedabad"], ["gandhinagar"], ["jaipur"],
        ["chandigarh"], ["mohali"], ["coimbatore"], ["indore"], ["mysuru", "mysore"], ["visakhapatnam", "vizag"],
        ["guwahati"], ["bhubaneswar"], ["lucknow"], ["nagpur"], ["vadodara", "baroda"], ["surat"], ["goa"],
        ["madurai"], ["mangaluru", "mangalore"], ["bhopal"], ["patna"], ["dehradun"], ["kozhikode", "calicut"],
    ],
    "united states": [
        ["new york", "nyc", "new york city"], ["san francisco", "sf bay area", "bay area"], ["seattle"], ["austin"],
        ["boston"], ["chicago"], ["los angeles"], ["denver"], ["atlanta"], ["san jose"], ["palo alto"],
        ["mountain view"], ["sunnyvale"], ["san mateo"], ["santa clara"], ["california"], ["texas"], ["washington"],
    ],
    "united kingdom": [["london"], ["manchester"], ["edinburgh"], ["cambridge"], ["bristol"], ["england"], ["scotland"]],
    "canada": [["toronto"], ["vancouver"], ["montreal"], ["ottawa"], ["waterloo"], ["ontario"], ["british columbia"]],
    "germany": [["berlin"], ["munich", "munchen"], ["hamburg"], ["frankfurt"], ["cologne", "koln"]],
    "netherlands": [["amsterdam"], ["rotterdam"], ["utrecht"], ["eindhoven"]],
    "ireland": [["dublin"], ["cork"]],
    "australia": [["sydney"], ["melbourne"], ["brisbane"], ["perth"]],
    "united arab emirates": [["dubai"], ["abu dhabi"]],
    "singapore": [],
}
_COUNTRY_NAMES = {
    "india": ["india", "bharat"],
    "united states": ["united states", "united states of america", "usa", "us", "u.s", "u.s.a"],
    "united kingdom": ["united kingdom", "uk", "great britain", "u.k"],
    "united arab emirates": ["united arab emirates", "uae"],
}
_REGIONS = {
    "apac": {"india", "singapore", "australia"},
    "asia pacific": {"india", "singapore", "australia"},
    "asia": {"india", "singapore"},
    "south asia": {"india"},
    "emea": {"united kingdom", "germany", "netherlands", "ireland", "united arab emirates"},
    "europe": {"united kingdom", "germany", "netherlands", "ireland"},
    "north america": {"united states", "canada"},
}
_NCR = ("ncr", "delhi ncr", "national capital region")
_NCR_CITIES = {"delhi", "gurugram", "noida", "faridabad", "ghaziabad"}

_CANONICAL = {name: names[0] for groups in _CITY_NAMES.values() for names in groups for name in names}
_ALIASES = {names[0]: names for groups in _CITY_NAMES.values() for names in groups}
_CITY_COUNTRY = {names[0]: country for country, groups in _CITY_NAMES.items() for names in groups}
_CANONICAL_COUNTRY = {
    name: country for country in _CITY_NAMES for name in _COUNTRY_NAMES.get(country, [country])
}

# What is left of "Remote - India (fully remote)" once these are gone is the place it is tied to.
_REMOTE_WORDS = {
    "remote", "remotely", "anywhere", "worldwide", "global", "globally", "international", "distributed", "virtual",
    "work", "from", "home", "wfh", "fully", "full", "first", "friendly", "only", "based", "eligible", "ok", "or",
    "and", "in", "the", "world", "location", "locations", "flexible", "any", "within", "office", "hq", "hybrid",
    "100", "position", "role", "time", "all", "multiple", "various",
}
# "Pune, MH, IN" and "IND-Noida"; but "Carmel, IN" is in Indiana.
_INDIA_CODE = re.compile(r"(?<=[,\s-])(?:IN|IND)\s*$|^IND(?=\s*-)")
_INDIANA = re.compile(
    r"\b(?:usa|united states|indiana|indianapolis|fort wayne|carmel|bloomington|evansville|south bend|west lafayette)\b", re.I
)
# Workday shows a job in several places as "3 Locations" and names them only on its page.
_SEVERAL_PLACES = re.compile(r"^\s*(\d+)\s+locations?\s*$", re.I)
_REMOTE_TEXT = re.compile(r"\b(remote|remotely|anywhere|work from home|wfh|worldwide|distributed)\b", re.I)


def _has(place: str, names: Iterable[str]) -> bool:
    return any(f" {name} " in place for name in names)


def names_no_place(location: str) -> bool:
    """True for "3 Locations", which says how many places but not which."""
    return bool(_SEVERAL_PLACES.match(location))


def _spell_country(location: str) -> str:
    """The job location with a trailing country code for India written out."""
    parts = location.split(";")
    return ";".join(p if _INDIANA.search(p) else _INDIA_CODE.sub("India", p) for p in parts)


def _place_words(value: str) -> str:
    # "BLR/HYD", "Bengaluru_India" and "U.S." all split into plain words.
    return " " + " ".join(re.findall(r"[^\W_]+(?:\.[^\W_]+)*", _plain(value))) + " "


def _countries_in(place: str) -> set[str]:
    found = {country for name, country in _CANONICAL_COUNTRY.items() if f" {name} " in place}
    found |= {_CITY_COUNTRY[canon] for name, canon in _CANONICAL.items() if f" {name} " in place}
    if _has(place, _NCR):
        found.add("india")
    return found


def _place_matches(wanted: str, place: str) -> bool:
    """Whether a normalised job location names the wanted place (aliases included)."""
    name = _place_words(wanted).strip()
    if not name:
        return False
    if name in _CANONICAL_COUNTRY:
        return _CANONICAL_COUNTRY[name] in _countries_in(place)
    # "Bengaluru, India" as a filter means the city: match on it when it names one we know.
    canon = _CANONICAL.get(name)
    if name in _NCR:
        return _has(place, _NCR) or any(_has(place, _ALIASES[c]) for c in _NCR_CITIES)
    if canon is None and "," in wanted:
        cities = {c for alias, c in _CANONICAL.items() if f" {alias} " in f" {name} "}
        canon = cities.pop() if len(cities) == 1 else None
    if canon:
        return _has(place, _ALIASES[canon]) or (canon in _NCR_CITIES and _has(place, _NCR))
    return f" {name} " in place


def _wanted_countries(places: list[str]) -> set[str]:
    found: set[str] = set()
    for place in places:
        found |= _countries_in(_place_words(place))
    return found


def _check_location(job: AnyJob, filters: Filters, reasons: list[str], notes: list[str]) -> None:
    wanted = [p.strip() for p in filters.locations if p.strip()]
    if not wanted:
        return
    # "Remote" typed as a location is a wish for remote roles, not a place.
    places = [p for p in wanted if _plain(p) not in ("remote", "anywhere")]
    allow_remote = filters.allow_remote or len(places) < len(wanted)
    listed = " or ".join(wanted)

    several = _SEVERAL_PLACES.match(job.location)
    if several and places:
        notes.append(f"listed for {several[1]} locations; open the posting to see which")
        return
    location = _place_words(_spell_country(job.location))
    if any(_place_matches(p, location) for p in places):
        return

    is_remote = job.remote is True or (job.remote is None and bool(_REMOTE_TEXT.search(job.location)))
    tied_to = [w for w in location.split() if w not in _REMOTE_WORDS]
    where = job.location.strip()

    if not is_remote:
        if not tied_to:
            notes.append("location not listed; check the posting")
            return
        countries = _countries_in(location)
        if countries and _only_country(location) and countries <= _wanted_countries(places):
            notes.append(f'the posting only says "{where}"; check which city')
            return
        reasons.append(f'location "{where}" is not one of: {listed}')
        return

    if not allow_remote:
        reasons.append(f'remote role ("{where or "Remote"}"), and remote roles are switched off')
        return
    if not places:
        if tied_to:
            notes.append(f'remote, listed for "{where}"')
        return
    if not tied_to:
        notes.append(f"remote with no country given; check that it takes people in {' or '.join(places)}")
        return
    wanted_countries = _wanted_countries(places)
    if _countries_in(location) & wanted_countries:
        notes.append(f'remote role listed for "{where}"')
        return
    for region, members in _REGIONS.items():
        if f" {region} " in location and members & wanted_countries:
            notes.append(f'remote role listed for "{where}"; check that it covers your country')
            return
    reasons.append(f'remote, but only for "{where}", not {" or ".join(places)}')


def _only_country(location: str) -> bool:
    """True for "India" or "Multiple locations, India": a country and no more exact place."""
    rest = location
    for name in sorted(_CANONICAL_COUNTRY, key=len, reverse=True):
        rest = rest.replace(f" {name} ", " ")
    return not [w for w in rest.split() if w not in _REMOTE_WORDS]


# ----------------------------------------------------------------------------
# Filters
# ----------------------------------------------------------------------------


def _money(amount: float, currency: str) -> str:
    if currency == "INR" and amount >= 100_000:
        return f"INR {amount / 100_000:.4g} lakh"
    return f"{currency} {amount:,.0f}".strip()


def _check_pay(job: AnyJob, filters: Filters, reasons: list[str], notes: list[str]) -> None:
    pay = job.pay
    if pay is None or (pay.min is None and pay.max is None):
        if filters.include_unknown_pay:
            notes.append("pay not listed")
        else:
            reasons.append("pay not listed, and roles without pay are switched off")
        return
    floor = filters.min_base_pay
    if floor <= 0:
        return
    currency, wanted = pay.currency.upper(), filters.pay_currency.strip().upper()
    if currency != wanted:
        notes.append(f"pay listed in {currency or 'an unknown currency'}, not compared")
        return
    annual = pay.annual_min()
    if annual is None:  # "up to X": only the ceiling is known
        annual = PayRange(min=pay.max, currency=currency, period=pay.period).annual_min() or 0
        if annual >= floor:
            notes.append(f"pay is listed as up to {_money(annual, currency)} a year, with no lower figure")
            return
    if annual < floor:
        reasons.append(f"base pay from {_money(annual, currency)} a year is below your floor of {_money(floor, wanted)}")


def _age_days(value: str) -> Optional[float]:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return max(0.0, (datetime.now(timezone.utc) - moment) / timedelta(days=1))


def _check_age(job: AnyJob, limit: int, reasons: list[str], notes: list[str]) -> None:
    posted = _age_days(job.posted_at)
    if posted is not None:
        if posted > limit:
            reasons.append(f"posted {int(posted)} days ago (your limit is {limit})")
        return
    # An edit is not a posting date: an old one proves the job is older still, a recent one proves nothing.
    updated, seen = _age_days(job.updated_at), _age_days(getattr(job, "first_seen_at", ""))
    if updated is not None and updated > limit:
        reasons.append(f"no posting date; last updated {int(updated)} days ago (your limit is {limit})")
    elif seen is not None and seen > limit:
        reasons.append(f"no posting date; first found {int(seen)} days ago (your limit is {limit})")
    else:
        notes.append("posting date not listed")


# --- titles: level and kind of work ------------------------------------------

_ROLE_WORD = re.compile(
    r"\b(?:back[\s-]?end|platform|infra(?:structure)?|sre|site[\s-]reliability|reliability|dev[\s-]?(?:sec)?[\s-]?ops|"
    r"cloud|distributed systems?|systems? engineer|production engineer|kubernetes|observability|storage|networking|"
    r"compute|server[\s-]?side|api)\b",
    re.I,
)
_OTHER_WORK = re.compile(
    r"\b(?:front[\s-]?end|ui engineer|ios|android|mobile|flutter|react native|qa|quality assurance|quality engineer|"
    r"test engineer|sdet|automation test|tester|data analyst|business analyst|data scientist|research scientist|analyst|"
    r"product manager|product owner|program manager|project manager|designer|sales|account executive|recruit(?:er|ing)|"
    r"marketing|support engineer|customer support|technical writer|solutions? (?:architect|consultant|engineer)|"
    r"pre[\s-]?sales|field engineer|hardware|asic|rtl|verification engineer|physical design|analog|silicon|firmware|embedded)\b",
    re.I,
)
_MANAGER = re.compile(r"\b(?:manager|director|head of|vice president|vp)\b", re.I)
_TOO_HIGH = re.compile(r"\b(?:staff|principal|distinguished|fellow|architect)\b", re.I)
_TOO_LOW = re.compile(
    r"\b(?:junior|jr|entry|associate|fresher|intern(?:ship)?|apprentice|trainee|graduate|new grad|campus)\b|"
    r"\b(?:engineer|developer|sde|swe)[\s-]*(?:i|1)\b(?![\s-]*(?:i|1))",
    re.I,
)
_LEVEL = re.compile(
    r"\b(?:senior|sr|ii|iii|[23]|(?:sde|swe)[\s-]?(?:[23]|iii?)|l4|l5|l6[012]|ic[23]|p[23]|level (?:2|ii)|"
    r"mts[\s-]?(?:[23]|iii?)|lead)\b",
    re.I,
)


def _unasked(pattern: re.Pattern[str], title: str, track: Optional[Track]) -> str:
    """The first word the pattern finds that the role's own keywords do not ask for."""
    wanted = [_words(k) for k in track.title_keywords] if track else []
    for match in pattern.finditer(title):
        word = _words(match.group(0))
        if not any(word in keyword for keyword in wanted):
            return " ".join(match.group(0).split())
    return ""


def _check_title(job: AnyJob, filters: Filters, track: Optional[Track], reasons: list[str]) -> None:
    title = job.title[:300]
    if any(re.search(p, title, re.I) for p in filters.title_include_patterns):
        return
    before = len(reasons)
    words = _words(title)
    for word in filters.title_exclude:
        if _hits(words, [word]):
            reasons.append(f'title contains "{word.strip()}"')
    for pattern in filters.title_exclude_patterns:
        if re.search(pattern, title, re.I):
            reasons.append(f'title matches your excluded pattern "{pattern}"')
    if len(reasons) > before:
        return  # one plain reason about the title is enough
    if not filters.allow_other_disciplines and (word := _unasked(_OTHER_WORK, title, track)):
        reasons.append(f'title is for another kind of work ("{word}")')
    elif not filters.allow_managers and (word := _unasked(_MANAGER, title, track)):
        reasons.append(f'management role ("{word}"), and those are switched off')
    if not filters.allow_junior and (word := _unasked(_TOO_LOW, title, track)):
        reasons.append(f'junior level ("{word}"), and those are switched off')
    elif not filters.allow_staff and (word := _unasked(_TOO_HIGH, title, track)):
        reasons.append(f'staff level or above ("{word}"), and those are switched off')
    if len(reasons) == before:
        known = any(p.search(title) for p in (_LEVEL, _TOO_LOW, _TOO_HIGH, _MANAGER))
        if not filters.allow_unlevelled and not known:
            reasons.append("title gives no level, and those are switched off")
    if filters.require_role_word and not _ROLE_WORD.search(title):
        reasons.append("title does not name backend, platform, infrastructure, SRE, DevOps or cloud work")


def apply_filters(job: AnyJob, filters: Filters, profile: Profile, track: Optional[Track] = None) -> FilterResult:
    """Every reason the job fails (plain words for the UI) plus soft notes. `track` is the
    role the job belongs to: its own keywords are never held against the title."""
    reasons: list[str] = []
    notes: list[str] = []

    company = _plain(job.company)
    include = [c.strip() for c in filters.companies_include if c.strip()]
    if include and not any(_plain(c) in company for c in include):
        reasons.append(f"{job.company} is not on your company list")
    blocked = next((c.strip() for c in filters.companies_exclude if c.strip() and _plain(c.strip()) in company), None)
    if blocked:
        reasons.append(f'{job.company} is on your excluded companies ("{blocked}")')

    _check_title(job, filters, track, reasons)
    _check_location(job, filters, reasons, notes)
    _check_pay(job, filters, reasons, notes)

    years, _ = parse_years(f"{job.title}\n{job.description_text}")
    if years is not None:
        if filters.max_years_required is not None and years > filters.max_years_required:
            reasons.append(f"asks for {years}+ years of experience (your limit is {filters.max_years_required})")
        elif profile.years_experience is not None and years > profile.years_experience:
            notes.append(f"asks for {years}+ years; your profile says {profile.years_experience:g}")

    if filters.posted_within_days > 0:
        _check_age(job, filters.posted_within_days, reasons, notes)

    return FilterResult(passed=not reasons, reasons=reasons, notes=notes)


def match_job(job: AnyJob, tracks: list[Track], filters: Filters, profile: Profile) -> tuple[Optional[int], FilterResult]:
    """Track assignment and filters together: a job with no track never passes."""
    track_id, _ = assign_track(job, tracks)
    result = apply_filters(job, filters, profile, next((t for t in tracks if t.id == track_id), None))
    if track_id is None:
        result = FilterResult(passed=False, reasons=[NO_TRACK_REASON, *result.reasons], notes=result.notes)
    return track_id, result


# ----------------------------------------------------------------------------
# Pay
# ----------------------------------------------------------------------------

_CURRENCIES = {
    "₹": "INR", "rs": "INR", "inr": "INR", "us$": "USD", "usd": "USD", "c$": "CAD", "ca$": "CAD", "cad": "CAD",
    "a$": "AUD", "au$": "AUD", "aud": "AUD", "s$": "SGD", "sg$": "SGD", "sgd": "SGD", "$": "USD", "£": "GBP",
    "gbp": "GBP", "€": "EUR", "eur": "EUR", "aed": "AED", "chf": "CHF", "pln": "PLN", "sek": "SEK",
}
_SYMBOL = r"(?:₹|£|€|(?<![a-z])(?:us|ca|c|au|a|sg|s)?\$|(?<![a-z])(?:rs\.?|inr|usd|cad|aud|sgd|gbp|eur|aed|chf|pln|sek)(?![a-z])\.?)"
_CODE = r"(?:inr|usd|cad|aud|sgd|gbp|eur|aed|chf|pln|sek)(?![a-z])"
_UNIT = r"(?:lpa|lakhs?|lacs?|crores?|crs?|million|billion|mn|bn|[lkmb])(?![a-z])"
_NUMBER = r"\d[\d,.]*\d|\d"
_PER = r"(?:\s*(?:/|per\s|an?\s)\s*(?:hour|hr|year|yr|annum|month)(?![a-z]))?"
_PAY = re.compile(
    rf"(?P<c1>{_SYMBOL})?\s*(?<![\w.,])(?P<n1>{_NUMBER})\s?(?P<u1>{_UNIT})?(?:\s*(?P<k1>{_CODE}))?"
    rf"(?:{_PER}\s*(?P<sep>-|–|—|~|to\s|and\s)\s*(?P<c2>{_SYMBOL})?\s*(?P<n2>{_NUMBER})\s?(?P<u2>{_UNIT})?(?:\s*(?P<k2>{_CODE}))?)?"
    r"(?P<plus>\s?\+)?",
    re.I,
)
_PERIODS = [
    ("hour", re.compile(r"\b(?:per|an|a)\s+(?:hour|hr)\b|/\s*(?:hour|hr|h)\b|\bhourly\b", re.I)),
    ("month", re.compile(r"\b(?:per|a)\s+month\b|/\s*(?:month|mo)\b|\bmonthly\b|\bp\.?\s?m\b\.?", re.I)),
    ("year", re.compile(r"\b(?:per|a)\s+(?:year|annum|yr)\b|/\s*(?:year|yr|annum)\b|\bannual(?:ly|ised|ized)?\b|\byearly\b|\bp\.?\s?a\b\.?|\blpa\b|\bper\s+anum\b", re.I)),
    ("other", re.compile(r"\b(?:per|a)\s+(?:day|week)\b|/\s*(?:day|week|wk)\b|\b(?:daily|weekly)\b", re.I)),
]
_PAY_WORD = re.compile(
    r"\b(?:salary|salaries|compensation|pay|base|ctc|package|remuneration|wage|stipend range|earn|earnings|ote)\b", re.I
)
_NOT_PAY = re.compile(
    r"\b(?:raised|raising|funding|funded|revenue|valuation|valued|arr|gmv|aum|series [a-h]|insurance|insured|cover|coverage|"
    r"mediclaim|stipend|allowance|bonus|budget|reimburse\w*|reward|referral|process\w*|transactions?|customers|users|"
    r"grant|savings?|saved|donat\w*|invest\w*|401)\b",
    re.I,
)
_NOT_PAY_AFTER = re.compile(
    r"^\s*(?:(?:in|of|for|worth|annual|yearly|monthly|home|wellness|learning|health|medical|sign-?on|signing|joining|"
    r"referral|retention|a|per|year|month|annum|your|the|and)\W+){0,4}"
    r"(?:bonus|insurance|cover|coverage|funding|revenue|arr|stipend|allowance|budget|users|customers|people|"
    r"merchants|transactions|downloads|families|reimbursement|employees|orders|sellers|equity|valuation)\b",
    re.I,
)


def _to_number(raw: str, unit: str) -> Optional[float]:
    if not unit and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
        raw = raw.replace(".", "")  # 65.000, as written in much of Europe
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


def _factor(unit: str) -> Optional[float]:
    if not unit:
        return 1
    if unit == "k":
        return 1_000
    if unit == "lpa" or unit[0] == "l":
        return 100_000
    if unit.startswith("cr"):
        return 10_000_000
    return None  # millions and billions are company money, not a salary


def _pay_from(match: re.Match[str], text: str, long_text: bool) -> tuple[Optional[PayRange], bool]:
    """(pay, a pay word stands next to it) for one candidate, or (None, False)."""
    unit1, unit2 = (match["u1"] or "").lower(), (match["u2"] or "").lower()
    symbols = [match[g] for g in ("c1", "k1", "c2", "k2") if match[g]]
    # A trailing code is more exact than "$": "$150,000 CAD".
    symbols.sort(key=lambda s: s.strip() == "$")
    currency = _CURRENCIES.get(symbols[0].lower().rstrip("."), "") if symbols else ""
    indian_unit = any(u.startswith(("l", "cr")) for u in (unit1, unit2))
    if indian_unit and currency not in ("", "INR"):
        return None, False
    if not currency and not indian_unit:
        return None, False

    before, after = text[max(0, match.start() - 90): match.start()], text[match.end(): match.end() + 60]
    # Stay inside the sentence or line.
    before = re.split(r"\n|(?<=[a-z)])[.;!?]\s", before)[-1]
    after = re.split(r"\n|[.;!?]\s", after)[0]
    pay_words, other_words = list(_PAY_WORD.finditer(before)), list(_NOT_PAY.finditer(before))
    has_pay_word = bool(pay_words) or bool(_PAY_WORD.search(after[:30]))
    if other_words and (not pay_words or pay_words[-1].start() < other_words[-1].start()):
        return None, False
    if _NOT_PAY_AFTER.match(after):
        return None, False

    n1 = _to_number(match["n1"], unit1)
    n2 = _to_number(match["n2"], unit2) if match["n2"] else None
    if n2 is not None and match["sep"].strip().lower() == "and" and not re.search(r"\bbetween\s*$", before, re.I):
        n2, unit2 = None, ""
    if n1 is None:
        return None, False
    if n2 is not None:  # "120-150k", "30L-45": the unit is shared
        if unit2 and not unit1 and n1 < 1000:
            unit1 = unit2
        elif unit1 and not unit2 and n2 < 1000:
            unit2 = unit1
    factor1, factor2 = _factor(unit1), _factor(unit2)
    if factor1 is None or factor2 is None:
        return None, False
    low: Optional[float] = n1 * factor1
    high = n2 * factor2 if n2 is not None else None
    if high is not None and high < low:
        return None, False

    # The period right after the figure wins; then one just before it.
    around = text[match.start(): match.end()] + after[:40]
    found = [(m.start(), name) for name, pattern in _PERIODS if (m := pattern.search(around))]
    if "lpa" in (unit1, unit2):
        period = "year"
    elif found:
        period = min(found)[1]
    else:
        period = next((name for name, pattern in _PERIODS if pattern.search(before[-45:])), "")
    if period == "other":
        return None, False
    stated = bool(period)
    top = high if high is not None else low
    currency = currency or "INR"
    if not period:
        # An unstated period is only safe to call annual when the figure is that large.
        if top < (100_000 if currency == "INR" else 15_000):
            return None, False
        period = "year"
    if long_text and not stated and not has_pay_word and (high is None or not symbols):
        return None, False
    if not currency or top > {"year": 150_000_000 if currency == "INR" else 5_000_000, "month": 20_000_000, "hour": 20_000}[period]:
        return None, False
    if period == "year" and top < (50_000 if currency == "INR" else 5_000):
        return None, False

    if high is None:
        if re.search(r"\b(?:up\s?to|maximum(?: of)?|max|not exceeding)\W*$", before, re.I):
            low, high = None, low
        elif not (match["plus"] or re.search(r"\b(?:from|starting(?: at)?|starts at|minimum(?: of)?|min|at least|above)\W*$", before, re.I)):
            high = low
    return PayRange(min=low, max=high, currency=currency, period=period), has_pay_word


def parse_pay(text: str) -> Optional[PayRange]:
    """The pay a text states, or None when there is none or it is ambiguous."""
    if not text:
        return None
    text = _squeeze(text)
    long_text = len(text) > 60
    first: Optional[PayRange] = None
    for match in _PAY.finditer(text):
        if not any(match[g] for g in ("c1", "k1", "u1", "c2", "k2", "u2")):
            continue
        pay, near_pay_word = _pay_from(match, text, long_text)
        if pay and near_pay_word:
            return pay
        first = first or pay
    return first


# ----------------------------------------------------------------------------
# Years of experience
# ----------------------------------------------------------------------------

_NUMBER_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten twelve fifteen".split())}
_NUMBER_WORDS.update(twelve=12, fifteen=15)
_N = r"(?:\d{1,2}(?:\.\d)?|" + "|".join(_NUMBER_WORDS) + r")"
_YEARS = re.compile(
    rf"(?<![\w.$₹£€/-])(?P<a>{_N})\s*(?:\(\s*\d{{1,2}}\s*\)\s*)?(?P<p1>\+|plus\b)?"
    rf"(?:\s*(?:-|–|—|to|or)\s*(?P<b>{_N})\s*(?:\(\s*\d{{1,2}}\s*\)\s*)?(?P<p2>\+|plus\b)?)?"
    r"\s*(?:or more\s+|\+\s*)?(?:years?|yrs?|yoe)(?![a-z])\.?['’]?",
    re.I,
)
_YEARS_BEFORE = re.compile(r"(?P<low>\b(?:minimum|min|at\s?least|atleast|more than|over|from)\b)?(?P<high>\b(?:up to|upto|less than|under|maximum|max)\b)?[\s:.]*(?:of\s+)?$", re.I)
_STORY_BEFORE = re.compile(
    r"\b(?:(?:in|over|for|within|during|across) the (?:last|past|next)|the (?:last|past|next)|past|next|last|"
    r"founded|established|for (?:over|more than|nearly|almost)|(?:our|company|team) (?:has|have|with)|we have|"
    r"we['’]ve|every|vest\w*(?: over)?|bond of|contract (?:of|for)|within)\s*(?:the\s+)?(?:over\s+)?$",
    re.I,
)
_STORY_AFTER = re.compile(
    r"^\s*(?:ago|old|in a row|running|in business|later|of (?:innovation|history|growth|heritage|excellence|trust|age|vesting|college|study|education|service)|"
    r"vesting|cliff|contract|bond|warranty|in the market|and counting|degree|bachelor|roadmap|anniversary)\b",
    re.I,
)
_EXPERIENCE = re.compile(r"\b(?:experience|exp|expertise|background|working|building|developing|hands-on|industry|professional|in (?:a|an|software|backend|devops))\b", re.I)
_PREFERRED = re.compile(r"\b(?:prefer(?:red|ably|ence)?|nice[- ]to[- ]have|a plus|bonus|ideally|good[- ]to[- ]have|desirable)\b", re.I)


def _years_number(raw: str) -> int:
    raw = raw.lower()
    return _NUMBER_WORDS[raw] if raw in _NUMBER_WORDS else int(float(raw))


def parse_years(text: str) -> tuple[Optional[int], Optional[int]]:
    """(min, max) years of experience asked for; (None, None) when the text states none.

    With several statements the highest firm minimum counts, since all of them apply. Years
    that are only preferred or nice to have do not count.
    """
    required: list[tuple[Optional[int], Optional[int]]] = []
    text = _squeeze(text or "")
    for match in _YEARS.finditer(text):
        line_start = text.rfind("\n", 0, match.start()) + 1
        before = text[max(line_start, match.start() - 60): match.start()]
        after = text[match.end(): match.end() + 90].split("\n", 1)[0]
        if _STORY_BEFORE.search(before) or _STORY_AFTER.match(after):
            continue
        low = _years_number(match["a"])
        high = _years_number(match["b"]) if match["b"] else None
        qualifier = _YEARS_BEFORE.search(before)
        at_least = bool(qualifier and qualifier["low"]) or bool(match["p1"] or match["p2"])
        at_most = bool(qualifier and qualifier["high"])
        near = bool(_EXPERIENCE.search(after) or _EXPERIENCE.search(before))
        if not (near or high is not None or at_least or "experience" in before.lower()):
            continue
        if (high or low) > 25 or (high is not None and high < low):
            continue
        entry: tuple[Optional[int], Optional[int]] = (low, high)
        if high is None and at_most:
            entry = (None, low)
        elif match["p2"]:
            entry = (low, None)
        sentence = re.split(r"[.;•]\s", text[max(line_start, match.start() - 200): match.start()])[-1]
        if not (_PREFERRED.search(sentence) or _PREFERRED.search(re.split(r"[.;•]", after)[0])):
            required.append(entry)
    if not required:
        return None, None
    return max(required, key=lambda e: -1 if e[0] is None else e[0])
