"""The eight systems added from the job watcher, the quirks shared by all, and detect/seed tables."""

import asyncio
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from jobrescue import repo
from jobrescue.apply.sites import SiteAllowlist
from jobrescue.models import Company, Job
from jobrescue.search import load_seeds
from jobrescue.sources import ADAPTERS, SourceError, amazon, base, eightfold, oracle, workday
from jobrescue.sources.base import host_part, iso_utc, with_country
from jobrescue.sources.detect import detect_board, detect_job

FIXTURES = Path(__file__).parent / "fixtures" / "sources"
run = asyncio.run


def fixture(name):
    return json.loads((FIXTURES / name).read_text("utf-8"))


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(base, "_sleep", sleep)
    return waited


def with_http(handler, call):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await call(http)

    return run(go())


def listing(company, handler):
    return with_http(handler, lambda http: ADAPTERS[company.ats].list_jobs(company, http))


def answers(payload, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, json=payload)

    return handler


WORKDAY = Company(name="Acme", ats="workday", token="acme.wd5.myworkdayjobs.com/ext", config={"url": "https://acme.wd5.myworkdayjobs.com/en-US/ext", "queries": ["q India"]})
EIGHTFOLD = Company(name="Quill", ats="eightfold", token="jobs.quill.example", config={"domain": "quill.example", "queries": ["site reliability"]})
ORACLE = Company(name="Tidepool", ats="oracle", token="tide.fa.oraclecloud.com/CX_1", config={"queries": ["software engineer"]})
AMAZON = Company(name="Amazon", ats="amazon", token="amazon")
ATLASSIAN = Company(name="Atlassian", ats="atlassian", token="atlassian")


def named(ats, token):
    return Company(name="Acme", ats=ats, token=token)


# --- the new systems -----------------------------------------------------------


def test_workable():
    seen = []
    first, second = listing(named("workable", "copperleaf"), answers(fixture("workable_jobs.json"), seen))
    assert str(seen[0].url) == "https://apply.workable.com/api/v1/widget/accounts/copperleaf"
    assert first.location == "Bengaluru, Karnataka, India; Bengaluru, India; Pune, India" and first.remote is None
    assert (first.external_id, first.posted_at, first.department) == ("AB12CD34EF", "2026-12-03T00:00:00Z", "Engineering")
    assert first.apply_url.endswith("/apply") and first.description_text == ""
    assert second.url == "https://apply.workable.com/copperleaf/j/FF00FF00FF/" and second.remote is True
    detail = {"description": "<p>Build.</p>", "requirements": "<li>3+ years of experience</li>", "benefits": None}
    full = with_http(answers(detail, seen), lambda http: ADAPTERS["workable"].fill_details(first, http))
    assert seen[-1].url.path == "/api/v1/accounts/copperleaf/jobs/AB12CD34EF"
    assert full.description_text == "Build.\n\n- 3+ years of experience"


def test_recruitee():
    seen = []
    (job,) = listing(named("recruitee", "fernway"), answers(fixture("recruitee_offers.json"), seen))
    assert str(seen[0].url) == "https://fernway.recruitee.com/api/offers/"
    assert (job.external_id, job.location, job.remote) == ("901", "Gurugram, Haryana, India", False)
    assert job.posted_at == "2026-12-01T10:00:00Z" and "4+ years" in job.description_text and job.raw["slug"] == "platform-engineer"
    with pytest.raises(SourceError):
        listing(named("recruitee", "evil.example/x"), answers({}))


def test_gem():
    seen = []
    first, second = listing(named("gem", "marigold"), answers(fixture("gem_posts.json"), seen))
    assert str(seen[0].url) == "https://api.gem.com/job_board/v0/marigold/job_posts/"
    assert first.location == "Bengaluru, India; Pune; Chennai" and first.department == "Infra" and first.description_text == "Go and Kafka"
    assert second.remote is True and second.posted_at == "2026-11-01T00:00:00Z" and second.description_text == "Keep it up"


def test_atlassian():
    first, second = listing(ATLASSIAN, answers(fixture("atlassian_listings.json")))
    assert first.external_id == "5001" and first.location == "Bengaluru - India; Remote - India"
    assert first.url == "https://careers.quill.example/jobs/5001" and first.description_text == "Join the team.\n\n5+ years of experience"
    assert second.url == "https://www.atlassian.com/company/careers/details/5002"


def test_amazon():
    seen = []
    first, second = listing(AMAZON, answers(fixture("amazon_search.json"), seen))
    assert str(seen[0].url) == (
        "https://www.amazon.jobs/en/search.json?normalized_country_code%5B%5D=IND&category%5B%5D=software-development"
        "&category%5B%5D=systems-quality-security-engineering&result_limit=100&offset=0&sort=recent"
    )
    assert first.url == "https://www.amazon.jobs/en/jobs/3000123/software-development-engineer-ii" and first.posted_at == "2026-12-14T00:00:00Z"
    assert first.location == "Hosur, Tamil Nadu, IND, India"
    assert "3+ years" in first.description_text and "9+ years" not in first.description_text
    assert second.url == "https://www.amazon.jobs/en/jobs/3000124"


def test_amazon_pages_and_cap(monkeypatch):
    monkeypatch.setattr(amazon, "PAGE_SIZE", 2)
    monkeypatch.setattr(amazon, "MAX_JOBS", 6)

    def board(hits):
        def handler(request):
            offset = int(request.url.params["offset"])
            return httpx.Response(200, json={"hits": hits, "jobs": [{"id_icims": str(i), "title": "X"} for i in range(offset, min(offset + 2, hits))]})
        return handler

    assert len(listing(AMAZON, board(4))) == 4 and not listing(AMAZON, board(4)).truncated
    many = listing(AMAZON, board(9))
    assert len(many) == 6 and many.truncated


def test_oracle():
    seen = []
    first, second = listing(ORACLE, answers(fixture("oracle_requisitions.json"), seen))
    assert len(seen) == 1 and str(seen[0].url) == (
        "https://tide.fa.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
        "&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber=CX_1,facetsList=NONE,limit=25,offset=0,"
        "keyword=%22software%20engineer%22,location=%22India%22"
    )
    assert first.location == "Bengaluru, Karnataka, India; Hyderabad, Telangana, India" and first.posted_at == "2026-12-10T00:00:00Z"
    assert first.url == "https://tide.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/55001"
    assert first.description_text == "Build payment services." and second.posted_at == ""
    assert listing(ORACLE, answers({"items": []})) == []


def test_oracle_pages_and_cap(monkeypatch):
    monkeypatch.setattr(oracle, "PAGE_SIZE", 2)
    monkeypatch.setattr(oracle, "MAX_PER_QUERY", 4)

    def board(total):
        def handler(request):
            offset = int(str(request.url).split("offset=")[1].split(",")[0])
            reqs = [{"Id": str(i), "Title": "X"} for i in range(offset, min(offset + 2, total))]
            return httpx.Response(200, json={"items": [{"TotalJobsCount": total, "requisitionList": reqs}]})
        return handler

    assert len(listing(ORACLE, board(3))) == 3
    full, over = listing(ORACLE, board(4)), listing(ORACLE, board(5))
    assert len(full) == 4 and not full.truncated and len(over) == 4 and over.truncated


def test_eightfold():
    seen = []
    first, second = listing(EIGHTFOLD, answers(fixture("eightfold_positions.json"), seen))
    assert str(seen[0].url) == "https://jobs.quill.example/api/apply/v2/jobs?domain=quill.example&location=India&query=site%20reliability&start=0&num=10"
    assert first.posted_at == "2025-12-01T00:00:00Z"  # t_create is in seconds
    assert first.location == "Hyderabad, India; Remote, India" and second.location == "Bengaluru, India"
    assert second.url == "https://jobs.quill.example/careers/job/790002"
    first.raw["config"] = EIGHTFOLD.config
    full = with_http(answers({"id": 790001, "job_description": "<p>Hi</p>"}, seen), lambda http: ADAPTERS["eightfold"].fill_details(first, http))
    assert str(seen[-1].url) == "https://jobs.quill.example/api/apply/v2/jobs/790001?domain=quill.example" and full.description_text == "Hi"
    with pytest.raises(SourceError, match="address"):
        listing(Company(name="Q", ats="eightfold", token="jobs.quill.example"), answers({}))


def test_eightfold_pages_and_cap(monkeypatch):
    monkeypatch.setattr(eightfold, "PAGE_SIZE", 2)
    monkeypatch.setattr(eightfold, "MAX_PAGES", 2)

    def board(total):
        def handler(request):
            start = int(request.url.params["start"])
            return httpx.Response(200, json={"count": total, "positions": [{"id": i, "name": "X"} for i in range(start, min(start + 2, total))]})
        return handler

    assert len(listing(EIGHTFOLD, board(3))) == 3
    assert not listing(EIGHTFOLD, board(4)).truncated and listing(EIGHTFOLD, board(5)).truncated


def test_default_queries_are_all_searched_and_duplicates_dropped():
    for company, payload, queries in (
        (WORKDAY, "workday_list.json", workday.QUERIES), (EIGHTFOLD, "eightfold_positions.json", eightfold.QUERIES),
        (ORACLE, "oracle_requisitions.json", oracle.QUERIES),
    ):
        seen = []
        config = {k: v for k, v in company.config.items() if k != "queries"}
        jobs = listing(company.model_copy(update={"config": config}), answers(fixture(payload), seen))
        assert len(seen) == len(queries) and len({j.external_id for j in jobs}) == len(jobs) > 1


# --- Workday -------------------------------------------------------------------


def test_workday_listing():
    seen = []
    first, second, third = listing(WORKDAY, answers(fixture("workday_list.json"), seen))
    assert (seen[0].method, str(seen[0].url)) == ("POST", "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/ext/jobs")
    assert json.loads(seen[0].content) == {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "q India"}
    assert [j.external_id for j in (first, second, third)] == ["R1001", "JR-2002", "R3003"]
    assert first.url == "https://acme.wd5.myworkdayjobs.com/en-US/ext/job/Pune/Senior-Software-Engineer--Platform_R1001-1"
    assert first.location == "3 Locations" and first.description_text == "" and first.posted_at < second.posted_at


def test_workday_token_alone_is_enough():
    seen = []
    listing(named("workday", "wd1.myworkdaysite.com/acme/Jobs"), answers({"total": 0, "jobPostings": []}, seen))
    assert str(seen[0].url) == "https://wd1.myworkdaysite.com/wday/cxs/acme/Jobs/jobs"
    with pytest.raises(SourceError, match="address"):
        listing(named("workday", "nonsense"), answers({}))


def test_workday_total_only_on_the_first_page():
    offsets = []

    def board(total):
        def handler(request):
            offset = json.loads(request.content)["offset"]
            offsets.append(offset)
            items = [{"title": "X", "externalPath": f"/job/a/X_R{i:04}"} for i in range(offset, min(offset + 20, total))]
            return httpx.Response(200, json={"total": total if offset == 0 else 0, "jobPostings": items})
        return handler

    assert len(listing(WORKDAY, board(45))) == 45 and offsets == [0, 20, 40]
    capped = listing(WORKDAY, board(130))
    assert len(capped) == 100 and capped.truncated and not listing(WORKDAY, board(100)).truncated


def test_workday_422_is_retried_with_a_plainer_text():
    texts = []

    def handler(request):
        texts.append(json.loads(request.content)["searchText"])
        return httpx.Response(422) if "India" in texts[-1] else httpx.Response(200, json=fixture("workday_list.json"))

    assert len(listing(WORKDAY, handler)) == 3 and texts == ["q India", "q"]
    with pytest.raises(SourceError, match="422"):
        listing(WORKDAY, lambda r: httpx.Response(422))


def test_workday_details_and_single_posting():
    seen = []
    first = listing(WORKDAY, answers(fixture("workday_list.json")))[0]
    first.raw["config"] = WORKDAY.config
    full = with_http(answers(fixture("workday_detail.json"), seen), lambda http: ADAPTERS["workday"].fill_details(first, http))
    assert seen[0].url.path == "/wday/cxs/acme/ext/job/Pune/Senior-Software-Engineer--Platform_R1001-1"
    assert full.location == "Bangalore; Hyderabad; Hosur; India" and full.remote is False
    assert full.posted_at == "2026-12-20T00:00:00Z" and full.description_text == "Own our clusters.\n\n- 4+ years of experience"
    one = with_http(answers(fixture("workday_detail.json"), seen), lambda http: ADAPTERS["workday"].fetch_posting(first.url + "/apply", WORKDAY, http))
    assert (one.external_id, one.title, one.url) == (first.external_id, first.title, first.url)
    with pytest.raises(SourceError):
        with_http(answers({"jobPostingInfo": None}), lambda http: ADAPTERS["workday"].fill_details(first, http))


def test_workday_requests_are_spaced_out(sleeps):
    active = peak = 0

    async def handler(request):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.001)
        active -= 1
        return httpx.Response(200, json={"total": 0, "jobPostings": []})

    async def many(http):
        await asyncio.gather(*(ADAPTERS["workday"].list_jobs(WORKDAY, http) for _ in range(6)))

    with_http(handler, many)
    assert peak <= 2 and len(sleeps) == 5 and all(0 < s <= 0.5 for s in sleeps)


# --- shared behaviour ------------------------------------------------------------


COMPANIES = [
    named("greenhouse", "a"), named("lever", "a"), named("ashby", "a"), named("smartrecruiters", "a"), named("workable", "a"),
    named("recruitee", "a"), named("gem", "a"), WORKDAY, EIGHTFOLD, ORACLE, AMAZON, ATLASSIAN,
]


def test_every_system_has_an_adapter_here():
    assert {c.ats for c in COMPANIES} | {"demo"} == set(ADAPTERS)


@pytest.mark.parametrize("company", COMPANIES, ids=lambda c: c.ats)
def test_bad_answers(company, sleeps):
    for response, not_found, status in ((httpx.Response(404), True, 404), (httpx.Response(500), False, 500), (httpx.Response(200, text="<html>"), False, 200)):
        with pytest.raises(SourceError) as info:
            listing(company, lambda r: response)
        assert (info.value.not_found, info.value.status) == (not_found, status)
    for payload in ("x", 3, {"jobs": 3, "content": "x", "offers": {}, "jobPostings": 1, "positions": 1, "items": 1}):
        with pytest.raises(SourceError):
            listing(company, answers(payload))


@pytest.mark.parametrize("company", COMPANIES, ids=lambda c: c.ats)
def test_rate_limits_are_waited_out(company, sleeps):
    count = 0

    def handler(request):
        nonlocal count
        count += 1
        if count < 3:
            return httpx.Response(429 if count == 1 else 503, headers={"retry-after": "7"} if count == 1 else {})
        return httpx.Response(500)

    with pytest.raises(SourceError, match="500"):
        listing(company, handler)
    assert count == 3 and [s for s in sleeps if s > 0.5] == [7, 8]


def test_rate_limit_gives_up(sleeps):
    with pytest.raises(SourceError) as info:
        listing(named("lever", "a"), lambda r: httpx.Response(429))
    assert info.value.status == 429 and sleeps == [3, 8, 20]


def test_greenhouse_offices_widen_the_location():
    def jobs(**kw):
        return listing(named("greenhouse", "a"), answers({"jobs": [{"id": 1, "title": "SRE", **kw}]}))[0]

    assert jobs(location={"name": "Hybrid"}, offices=[{"name": "India", "location": None}]).location == "Hybrid; India"
    assert jobs(location={"name": "Bengaluru, India"}, offices=[{"name": "BLR", "location": "Bengaluru, India"}, {"name": "India"}]).location == "Bengaluru, India"
    remote = jobs(location={"name": "London"}, offices=[{"name": "Remote"}])
    assert remote.location == "London; Remote" and remote.remote is None


def test_smartrecruiters_asks_for_one_country():
    seen = []
    item = {"id": "1", "name": "SRE", "location": {"city": "Hosur", "country": "in", "fullLocation": "Hosur, TN"}}
    (job,) = listing(named("smartrecruiters", "Acme"), answers({"totalFound": 1, "content": [item]}, seen))
    assert dict(seen[0].url.params) == {"country": "in", "limit": "100", "offset": "0"} and job.location == "Hosur, TN, India"
    listing(Company(name="A", ats="smartrecruiters", token="Acme", config={"country": ""}), answers({"totalFound": 0, "content": []}, seen))
    assert "country" not in seen[1].url.params


def test_lever_eu_config_goes_straight_to_the_eu_host():
    seen = []
    listing(Company(name="A", ats="lever", token="a", config={"eu": True}), answers([], seen))
    assert [r.url.host for r in seen] == ["api.eu.lever.co"]


NOW = datetime(2026, 12, 28, 20, 0, tzinfo=timezone.utc)  # already the 29th in India


@pytest.mark.parametrize(
    "value, expected",
    [
        ("Posted Today", "2026-12-29T00:00:00Z"), ("Posted Yesterday", "2026-12-28T00:00:00Z"), ("Posted 3 Days Ago", "2026-12-26T00:00:00Z"),
        ("Posted 30+ Days Ago", "2026-11-28T00:00:00Z"), (1764547200, "2025-12-01T00:00:00Z"), ("1764547200", "2025-12-01T00:00:00Z"),
        (1764547200000, "2025-12-01T00:00:00Z"), ("December 14, 2026", "2026-12-14T00:00:00Z"), ("Dec 14, 2026", "2026-12-14T00:00:00Z"),
        ("2026-12-01 10:00:00 UTC", "2026-12-01T10:00:00Z"), ("2026-12-01T10:00:00+05:30", "2026-12-01T04:30:00Z"), ("soon", ""), ("", ""), (None, ""),
    ],
)
def test_posting_dates(value, expected):
    assert iso_utc(value, NOW) == expected


def test_with_country_and_host_part():
    assert with_country("Indiana", "in") == "Indiana, India" and with_country("Pune, India", "IN") == "Pune, India"
    assert host_part("Jobs.Acme.example") == "jobs.acme.example"
    for bad in ("localhost", "10.0.0.1", "acme.example/x", "acme.example:80", "printer.local", "a@b.example", None, "", "..", "x.example#"):
        with pytest.raises(SourceError):
            host_part(bad)


# --- detect ----------------------------------------------------------------------

ADOBE = {"url": "https://acme.wd5.myworkdayjobs.com/en-US/external_experienced"}


@pytest.mark.parametrize(
    "url, ats, token, job, config",
    [
        ("https://acme.wd5.myworkdayjobs.com/en-US/external_experienced", "workday", "acme.wd5.myworkdayjobs.com/external_experienced", "", ADOBE),
        ("acme.wd5.myworkdayjobs.com/external_experienced?q=x", "workday", "acme.wd5.myworkdayjobs.com/external_experienced", "", ADOBE),
        ("https://acme.wd5.myworkdayjobs.com/en-US/external_experienced/job/Pune/SRE_R-12/apply/applyManually", "workday",
         "acme.wd5.myworkdayjobs.com/external_experienced", "R-12", ADOBE),
        ("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/external_experienced/jobs", "workday", "acme.wd5.myworkdayjobs.com/external_experienced", "", ADOBE),
        ("https://wd1.myworkdaysite.com/en-US/recruiting/wf/AcmeJobs", "workday", "wd1.myworkdaysite.com/wf/AcmeJobs", "",
         {"url": "https://wd1.myworkdaysite.com/en-US/recruiting/wf/AcmeJobs"}),
        ("https://apply.workable.com/acme/", "workable", "acme", "", {}),
        ("https://apply.workable.com/acme/j/AB12CD/apply", "workable", "acme", "AB12CD", {}),
        ("https://apply.workable.com/api/v1/widget/accounts/acme", "workable", "acme", "", {}),
        ("https://acme.workable.com/jobs", "workable", "acme", "", {}),
        ("https://acme.recruitee.com", "recruitee", "acme", "", {}),
        ("https://acme.recruitee.com/o/platform-engineer", "recruitee", "acme", "platform-engineer", {}),
        ("https://acme.eightfold.ai/careers", "eightfold", "acme.eightfold.ai", "", {"domain": "acme.com"}),
        ("https://acme.eightfold.ai/careers?domain=acme.io&pid=77", "eightfold", "acme.eightfold.ai", "77", {"domain": "acme.io"}),
        ("https://jobs.acme.example/careers?domain=acme.example&query=x", "eightfold", "jobs.acme.example", "", {"domain": "acme.example"}),
        ("https://explore.jobs.netflix.net/careers/job/790298-swe", "eightfold", "explore.jobs.netflix.net", "790298", {"domain": "netflix.com"}),
        ("https://acme.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/requisitions", "oracle", "acme.fa.oraclecloud.com/CX_1001", "",
         {"host": "acme.fa.oraclecloud.com", "site": "CX_1001"}),
        ("https://acme.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/55001/?utm=x", "oracle", "acme.fa.us2.oraclecloud.com/CX_1", "55001",
         {"host": "acme.fa.us2.oraclecloud.com", "site": "CX_1"}),
        ("https://www.amazon.jobs/en/jobs/3000123/sde-ii", "amazon", "amazon", "3000123", {}),
        ("https://amazon.jobs/en/search?country=IND", "amazon", "amazon", "", {}),
        ("https://www.atlassian.com/company/careers/details/5001", "atlassian", "atlassian", "5001", {}),
        ("https://jobs.gem.com/acme/g1", "gem", "acme", "g1", {}),
    ],
)
def test_detect_new_systems(url, ats, token, job, config):
    board, ref = detect_board(url), detect_job(url)
    assert (board.ats, board.token, board.config) == (ats, token, config) and board.name
    assert (ref.external_id if ref else "") == job
    # What the companies API does with it.
    saved = repo.upsert_company(Company(name=board.name, ats=board.ats, token=board.token, config=board.config))
    assert repo.list_companies()[0] == saved and saved.config == config


@pytest.mark.parametrize(
    "url",
    ["https://acme.wd5.myworkdayjobs.com/", "https://myworkdayjobs.com/x", "https://apply.workable.com/j/AB12CD/", "https://www.workable.com/x",
     "https://jobs.workable.com/search", "https://www.recruitee.com/", "https://acme.example/careers?domain=not%20a%20host", "https://app.eightfold.ai/x",
     "https://127.0.0.1/careers?domain=acme.example", "https://acme.oraclecloud.com/other", "https://www.atlassian.com/software/jira",
     "https://acme.myworkdayjobs.com.evil.example/ext", "https://jobs.gem.com/", "https://acme.example/careers"],
)
def test_detect_refuses(url):
    assert detect_board(url) is None and detect_job(url) is None


def test_upsert_keeps_an_existing_config():
    first = repo.upsert_company(Company(name="A", ats="workday", token="t", config={"url": "one"}))
    assert repo.upsert_company(Company(name="A", ats="workday", token="t", config={"url": "two"})) == first
    repo.upsert_company(Company(name="B", ats="workday", token="u"))
    assert repo.upsert_company(Company(name="B", ats="workday", token="u", config={"url": "two"})).config == {"url": "two"}


# --- seeds -----------------------------------------------------------------------


def test_seed_companies():
    seeds = load_seeds()
    assert Counter(s.ats for s in seeds) == {
        "auto": 106, "manual": 74, "greenhouse": 32, "workday": 31, "oracle": 7, "smartrecruiters": 2, "amazon": 1,
        "eightfold": 1, "atlassian": 1, "ashby": 1, "gem": 1, "recruitee": 1,
    }
    assert len({(s.ats, s.token) for s in seeds}) == len({s.name.casefold() for s in seeds}) == len(seeds) == 258
    for seed in seeds:
        assert seed.config["group"] and seed.source == "seed" and seed.enabled
        if seed.ats == "manual":
            assert seed.config["note"]
        elif seed.ats == "auto":
            assert seed.config["slugs"]
        else:
            board = detect_board(seed.careers_url)
            assert (board.ats, board.token) == (seed.ats, seed.token)


def test_every_searchable_seed_builds_its_requests():
    """No seed fails on its own settings: every one of them reaches its board."""
    for seed in load_seeds():
        if seed.ats in ("auto", "manual"):
            continue
        with pytest.raises(SourceError, match="HTTP 500"):
            listing(seed, lambda r: httpx.Response(500))


def test_apply_allowlist_knows_the_new_forms():
    job = Job(id=1, ats="workday", company="A", company_token="t", external_id="1", title="x", url="https://careers.acme.example/1")
    allowed = SiteAllowlist(job)
    assert allowed.allows("https://acme.wd5.myworkdayjobs.com/x") and not allowed.allows("https://acme.recruitee.com/")
