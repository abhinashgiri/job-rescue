import time
from datetime import datetime, timedelta, timezone

import pytest

from jobrescue.matching import NO_TRACK_REASON, apply_filters, assign_track, match_job, parse_pay, parse_years
from jobrescue.models import Filters, Job, JobPosting, PayRange, Profile, Track

L = 100_000


def posting(**kw):
    base = dict(ats="lever", company="Fernway", company_token="f", external_id="1", title="Backend Engineer",
                location="Bengaluru, India", url="https://example.com/1")
    return JobPosting(**{**base, **kw})


@pytest.mark.parametrize(
    "text, expected",
    [
        ("₹30-45 LPA", (30 * L, 45 * L, "INR", "year")),
        ("30 to 45 lakhs per annum", (30 * L, 45 * L, "INR", "year")),
        ("INR 3,000,000", (30 * L, 30 * L, "INR", "year")),
        ("₹25,00,000 - ₹35,00,000", (25 * L, 35 * L, "INR", "year")),
        ("1.2 Cr", (120 * L, 120 * L, "INR", "year")),
        ("₹30L - ₹45L", (30 * L, 45 * L, "INR", "year")),
        ("Rs. 12 lakhs", (12 * L, 12 * L, "INR", "year")),
        ("up to ₹40 LPA", (None, 40 * L, "INR", "year")),
        ("₹30 LPA+", (30 * L, None, "INR", "year")),
        ("₹80,000 per month", (80_000, 80_000, "INR", "month")),
        ("$150,000 - $200,000 a year", (150_000, 200_000, "USD", "year")),
        ("USD 120k-150k", (120_000, 150_000, "USD", "year")),
        ("$120-150k", (120_000, 150_000, "USD", "year")),
        ("120,000 - 150,000 USD", (120_000, 150_000, "USD", "year")),
        ("between $100,000 and $120,000", (100_000, 120_000, "USD", "year")),
        ("$150,000 and 4 weeks off", (150_000, 150_000, "USD", "year")),
        ("$150,000 CAD", (150_000, 150_000, "CAD", "year")),
        ("£70,000", (70_000, 70_000, "GBP", "year")),
        ("€65.000", (65_000, 65_000, "EUR", "year")),
        ("$45/hour", (45, 45, "USD", "hour")),
        ("$50/hr - $70/hr", (50, 70, "USD", "hour")),
        ("We raised $100 million. The base salary range for this role is $185,000 - $240,000 plus bonus and equity.",
         (185_000, 240_000, "USD", "year")),
        ("Annual sign-on bonus $20,000. A lot of other text pads this. The pay is $160k to $190k per year.",
         (160_000, 190_000, "USD", "year")),
        ("42", None), ("30-45", None), ("2020-2024", None), ("₹80,000", None), ("$50", None), ("401k match", None),
        ("$20 a day", None), ("5 lakh users", None), ("₹500 crore revenue", None), ("", None),
        ("We raised $150M in funding. Our team handles $2,000,000 of payments daily for people everywhere.", None),
        ("Benefits: health insurance cover of ₹5 lakhs and a learning budget of $1,000 a year for you and your family.", None),
        ("We serve 10 crore users and 50 lakh merchants across India, with a wide set of products for all.", None),
    ],
)
def test_parse_pay(text, expected):
    pay = parse_pay(text)
    assert (pay and (pay.min, pay.max, pay.currency, pay.period)) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("3+ years", (3, None)), ("3-5 years", (3, 5)), ("minimum of 4 years", (4, None)), ("at least 2 yrs", (2, None)),
        ("5 to 8 years of experience", (5, 8)), ("three to five years of experience", (3, 5)), ("Three (3)+ years", (3, None)),
        ("0-2 years exp", (0, 2)), ("up to 3 years of experience", (None, 3)), ("SDE II (3-6 Yrs)", (3, 6)),
        ("5+ years of backend experience\n2+ years with Go\n8+ years preferred", (5, None)),
        ("401(k) and 24/7", (None, None)), ("founded 10 years ago", (None, None)), ("We have 20 years of history", (None, None)),
        ("vesting over 4 years with a 1 year cliff", (None, None)), ("over the past 10 years we built", (None, None)),
        ("a 4-year degree", (None, None)), ("", (None, None)),
    ],
)
def test_parse_years(text, expected):
    assert parse_years(text) == expected


TRACKS = [
    Track(id=1, name="Backend", title_keywords=["backend", "software engineer", "SDE 2", "Go"], exclude_keywords=["frontend", "manager"]),
    Track(id=2, name="Platform", title_keywords=["platform", "platform engineer", "SRE", "site reliability", "devops", "C++"]),
]


@pytest.mark.parametrize(
    "title, track",
    [
        ("Senior Back-End Engineer", 1), ("Software Engineer, Backend", 1), ("SDE-II (Payments)", 1), ("SDE2", 1),
        ("Platform Engineer", 2), ("Software Engineer, Platform", 1), ("Dev Ops Engineer", 2), ("SRE", 2), ("C++ Developer", 2),
        ("Site-Reliability Engineer", 2), ("Google Ads Specialist", None), ("Backend Engineering Manager", None),
        ("Software Engineer - Front End", None), ("Accountant", None), ("C Developer", None),
    ],
)
def test_assign_track(title, track):
    found, strength = assign_track(posting(title=title), TRACKS)
    assert found == track and (strength > 0) == (track is not None)


def check(filters, profile=None, **kw):
    return apply_filters(posting(**kw), Filters(**filters), profile or Profile())


@pytest.mark.parametrize(
    "wanted, location, remote, passed",
    [
        (["Bangalore"], "Bengaluru, Karnataka", None, True),
        (["bengaluru"], "BLR/HYD", None, True),
        (["Bengaluru, India"], "Bangalore", None, True),
        (["Gurgaon"], "Gurugram", None, True),
        (["Bombay"], "Navi Mumbai", None, True),
        (["Delhi NCR"], "Noida", None, True),
        (["Noida"], "Delhi NCR", None, True),
        (["Delhi"], "Pune", None, False),
        (["India"], "Hyderabad", None, True),
        (["India"], "Indianapolis, Indiana", None, False),
        (["Pune"], "San Francisco, CA; Pune", None, True),
        (["Bengaluru"], "India", None, True),  # a note asks to check the city
        (["Bengaluru"], "Chennai, India", None, False),
        (["Bengaluru"], "", None, True),
        ([], "Anywhere at all", None, True),
        # remote
        (["Bengaluru"], "Remote - India", None, True),
        (["Bengaluru"], "Remote", None, True),
        (["Bengaluru"], "Anywhere", None, True),
        (["Bengaluru"], "Remote, APAC", None, True),
        (["Bengaluru"], "Pune", True, True),
        (["Bengaluru"], "Remote - US", None, False),
        (["Bengaluru"], "Remote (United States)", True, False),
        (["Bengaluru"], "Remote - EMEA", None, False),
        (["Bengaluru"], "San Francisco", True, False),
        (["Bengaluru", "Remote"], "Remote - US", None, False),
        (["Remote"], "Remote - US", None, True),
        (["Remote"], "Pune", None, False),
        (["London"], "Remote - UK", None, True),
        (["Bengaluru"], "Hybrid - Pune", False, False),
    ],
)
def test_locations(wanted, location, remote, passed):
    result = check({"locations": wanted}, location=location, remote=remote)
    assert result.passed is passed, result


def test_remote_switched_off_and_notes():
    off = check({"locations": ["Pune"], "allow_remote": False}, location="Remote")
    assert not off.passed and "switched off" in off.reasons[0]
    assert check({"locations": ["Pune"], "allow_remote": False}, location="Pune", remote=True).passed
    us = check({"locations": ["Pune"]}, location="Remote - US")
    assert us.reasons == ['remote, but only for "Remote - US", not Pune']
    assert any("no country" in n for n in check({"locations": ["Pune"]}, location="Remote").notes)


def test_pay_filter():
    f = {"min_base_pay": 30 * L}
    inr = lambda **kw: PayRange(currency="INR", period="year", **kw)
    assert check(f, pay=inr(min=30 * L, max=40 * L)).passed
    low = check(f, pay=inr(min=20 * L, max=28 * L))
    assert low.reasons == ["base pay from INR 20 lakh a year is below your floor of INR 30 lakh"]
    assert check(f, pay=PayRange(min=2.6 * L, currency="INR", period="month")).passed
    assert check(f, pay=inr(max=40 * L)).passed and not check(f, pay=inr(max=20 * L)).passed
    usd = check(f, pay=PayRange(min=10, currency="USD", period="hour"))
    assert usd.passed and usd.notes == ["pay listed in USD, not compared"]
    assert check(f).passed and check(f).notes == ["pay not listed"]
    assert not check({**f, "include_unknown_pay": False}).passed


def test_company_title_years_and_all_reasons():
    assert check({"companies_include": ["fern"]}).passed and not check({"companies_include": ["other"]}).passed
    assert check({"title_exclude": ["intern"]}, title="Internal Tools Engineer").passed
    result = check(
        {"companies_exclude": ["FERNWAY"], "title_exclude": ["Staff"], "locations": ["Pune"], "max_years_required": 5},
        title="Staff Backend Engineer", description_text="8+ years of experience",
    )
    assert len(result.reasons) == 4 and not result.passed
    note = check({}, Profile(years_experience=3.5), description_text="5+ years of experience")
    assert note.passed and "asks for 5+ years; your profile says 3.5" in note.notes


def test_posted_within():
    def ago(days):
        return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    f = {"posted_within_days": 7}
    assert check(f, posted_at=ago(3)).passed and not check(f, posted_at=ago(9), updated_at=ago(1)).passed
    assert check(f, updated_at=ago(1)).passed and "posting date not listed" in check(f).notes
    job = Job(id=1, **posting().model_dump(exclude={"raw"}), first_seen_at=ago(30))
    assert not apply_filters(job, Filters(**f), Profile()).passed


def test_no_track_never_passes():
    track_id, result = match_job(posting(title="Accountant"), TRACKS, Filters(), Profile())
    assert track_id is None and not result.passed and result.reasons == [NO_TRACK_REASON]


@pytest.mark.parametrize("evil", [" " * 60_000, "\n" * 60_000, " \n" * 30_000, "1 " * 30_000, "$ " * 30_000, "1,1." * 15_000])
def test_parsers_stay_fast_on_junk(evil):
    started = time.monotonic()
    assert parse_pay(evil) is None and parse_years(evil) == (None, None)
    assert time.monotonic() - started < 2
