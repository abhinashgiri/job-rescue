import json
from pathlib import Path

import httpx
import pytest

from jobrescue.models import Company, PayRange
from jobrescue.sources import ADAPTERS, SourceError
from jobrescue.sources import smartrecruiters
from jobrescue.sources.detect import detect_board, detect_job
from jobrescue.sources.html import html_to_text, page_info
from jobrescue.sources.base import iso_utc

FIXTURES = Path(__file__).parent / "fixtures" / "sources"


def fixture(name):
    return json.loads((FIXTURES / name).read_text("utf-8"))


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def run(coro):
    import asyncio

    return asyncio.run(coro)


def listing(ats, token, handler, name="Acme"):
    async def go():
        async with client(handler) as http:
            return await ADAPTERS[ats].list_jobs(Company(name=name, ats=ats, token=token), http)

    return run(go())


def test_greenhouse():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json=fixture("greenhouse_jobs.json"))

    first, second, odd = listing("greenhouse", "lanternworks", handler)
    assert seen == ["https://boards-api.greenhouse.io/v1/boards/lanternworks/jobs?content=true"]
    assert first.external_id == "4100001" and first.company == "Acme"
    assert first.description_text == "Build reliable services.\n\n- 3+ years of experience\n- Go & Kafka\n\nSalary: ₹30-42 LPA"
    assert first.pay == PayRange(min=3_000_000, max=4_200_000, currency="INR", period="year")
    assert (first.posted_at, first.updated_at) == ("2026-12-01T03:30:00Z", "2026-12-10T15:55:28Z")
    assert first.department == "Engineering" and first.remote is None
    assert "content" not in first.raw
    assert second.remote is True and second.pay.min == 150_000 and second.pay.currency == "USD"
    assert odd.location == "" and odd.updated_at == "" and odd.url.endswith("/jobs/4100003")


def test_lever():
    first, remote, odd = listing("lever", "tidepool-labs", lambda r: httpx.Response(200, json=fixture("lever_postings.json")))
    assert first.location == "Pune; Hyderabad" and first.remote is False
    assert first.pay == PayRange(min=3_500_000, max=5_000_000, currency="INR", period="year")
    assert "Requirements\n- 4 years of experience\n- Kubernetes" in first.description_text.replace("\n\n", "\n")
    assert first.posted_at == "2025-12-01T00:00:00Z"
    assert remote.location == "Remote - India" and remote.remote is True and remote.description_text == "Keep it up."
    assert remote.apply_url.endswith("/apply")
    assert odd.pay is None and odd.remote is None


def test_lever_falls_back_to_eu():
    def handler(request):
        if request.url.host == "api.eu.lever.co":
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={"ok": False})

    assert listing("lever", "eu-co", handler) == []


def test_ashby():
    first, hybrid = listing("ashby", "quillstack", lambda r: httpx.Response(200, json=fixture("ashby_board.json")))
    assert first.location == "Remote - India; Bengaluru" and first.remote is True
    assert first.pay == PayRange(min=4_000_000, max=5_500_000, currency="INR", period="year")
    assert first.description_text == "Hi there.\n\nBye."
    assert hybrid.remote is False and hybrid.external_id == "bbbbbbbb-2222-4333-8444-555555555555"


def test_smartrecruiters_list_and_details():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        detail = request.url.path.endswith("744000000000001")
        return httpx.Response(200, json=fixture("smartrecruiters_detail.json" if detail else "smartrecruiters_list.json"))

    async def go():
        async with client(handler) as http:
            adapter = ADAPTERS["smartrecruiters"]
            jobs = await adapter.list_jobs(Company(name="Marigold", ats="smartrecruiters", token="Marigold"), http)
            return jobs, await adapter.fill_details(jobs[0], http)

    jobs, full = run(go())
    assert len(calls) == 2  # one page, one detail
    assert jobs[0].location == "Bengaluru, KA, India" and jobs[0].remote is False and jobs[0].description_text == ""
    assert not jobs.truncated
    assert full.description_text.startswith("Company Description\nWe sell plants.")
    assert full.apply_url.endswith("?oga=true") and full.pay.min == 2_000_000


def test_smartrecruiters_pages_and_cap(monkeypatch):
    monkeypatch.setattr(smartrecruiters, "MAX_PAGES", 2)

    def handler(request):
        offset = int(request.url.params["offset"])
        return httpx.Response(200, json={"totalFound": 6, "content": [{"id": str(offset + i), "name": "X"} for i in range(2)]})

    jobs = listing("smartrecruiters", "Big", handler)
    assert [j.external_id for j in jobs] == ["0", "1", "2", "3"] and jobs.truncated


@pytest.mark.parametrize("ats", ["greenhouse", "lever", "ashby", "smartrecruiters"])
def test_errors(ats):
    for response, not_found in ((httpx.Response(404), True), (httpx.Response(500), False), (httpx.Response(200, text="<html>"), False)):
        with pytest.raises(SourceError) as info:
            listing(ats, "nope", lambda r: response)
        assert info.value.not_found is not_found

    def down(request):
        raise httpx.ConnectError("no route")

    with pytest.raises(SourceError) as info:
        listing(ats, "nope", down)
    assert not info.value.not_found


@pytest.mark.parametrize("ats", ["greenhouse", "ashby", "smartrecruiters"])
@pytest.mark.parametrize("payload", [[], "x", {}, {"jobs": None, "content": 3}])
def test_missing_job_list_is_an_error_not_an_empty_board(ats, payload):
    with pytest.raises(SourceError):
        listing(ats, "odd", lambda r: httpx.Response(200, json=payload))


@pytest.mark.parametrize("ats", ["greenhouse", "ashby", "smartrecruiters"])
def test_odd_items_are_skipped(ats):
    payload = {"jobs": [1, None, {}, {"id": {}, "title": []}], "content": ["x", {"name": 3}]}
    assert listing(ats, "odd", lambda r: httpx.Response(200, json=payload)) == []


UUID = "11111111-2222-4333-8444-555555555555"


@pytest.mark.parametrize(
    "url, ats, token, job",
    [
        ("https://boards.greenhouse.io/acme", "greenhouse", "acme", ""),
        ("https://job-boards.greenhouse.io/acme/", "greenhouse", "acme", ""),
        ("https://job-boards.eu.greenhouse.io/acme/jobs/123456?gh_src=abc", "greenhouse", "acme", "123456"),
        ("HTTPS://Boards.Greenhouse.IO/acme/Jobs/123456/", "greenhouse", "acme", "123456"),
        ("https://boards.greenhouse.io/embed/job_board?for=acme", "greenhouse", "acme", ""),
        ("https://boards.greenhouse.io/embed/job_board/js?for=acme", "greenhouse", "acme", ""),
        ("https://boards.greenhouse.io/embed/job_app?for=acme&token=123456", "greenhouse", "acme", "123456"),
        ("https://boards.greenhouse.io/acme?gh_jid=99887", "greenhouse", "acme", "99887"),
        ("https://boards-api.greenhouse.io/v1/boards/acme/jobs/42?questions=true", "greenhouse", "acme", "42"),
        ("https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true", "greenhouse", "acme", ""),
        ("jobs.lever.co/Acme", "lever", "Acme", ""),
        (f"https://jobs.lever.co/acme/{UUID}/apply?lever-source=x", "lever", "acme", UUID),
        (f"https://jobs.eu.lever.co/acme/{UUID.upper()}", "lever", "acme", UUID),
        (f"https://api.lever.co/v0/postings/acme/{UUID}", "lever", "acme", UUID),
        ("https://api.lever.co/v0/postings/acme?mode=json", "lever", "acme", ""),
        ("https://jobs.ashbyhq.com/Acme.ai", "ashby", "Acme.ai", ""),
        ("https://jobs.ashbyhq.com/Acme%20Labs/", "ashby", "Acme Labs", ""),
        (f"https://jobs.ashbyhq.com/acme/{UUID}/application", "ashby", "acme", UUID),
        ("https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true", "ashby", "acme", ""),
        ("https://careers.smartrecruiters.com/Acme?search=x", "smartrecruiters", "Acme", ""),
        ("https://jobs.smartrecruiters.com/Acme/743999691144439-devops-engineer", "smartrecruiters", "Acme", "743999691144439"),
        (f"https://jobs.smartrecruiters.com/oneclick-ui/company/Acme/publication/{UUID}?dcr_ci=Acme", "smartrecruiters", "Acme", UUID),
        ("https://api.smartrecruiters.com/v1/companies/Acme/postings/7439996911", "smartrecruiters", "Acme", "7439996911"),
        ("http://127.0.0.1:8787/demo/jobs/some-slug", "demo", "practice", "some-slug"),
    ],
)
def test_detect(url, ats, token, job):
    board, ref = detect_board(url), detect_job(url)
    assert (board.ats, board.token) == (ats, token)
    assert (ref.external_id if ref else "") == job
    if ref:
        assert (ref.ats, ref.token) == (ats, token)


@pytest.mark.parametrize(
    "url",
    ["", "   ", "not a url", "https://example.com/careers?gh_jid=123", "https://jobs.lever.co/", "https://boards.greenhouse.io",
     "https://boards.greenhouse.io/embed/job_board", "ftp://jobs.lever.co/acme", "https://jobs.lever.co.evil.example/acme",
     "https://api.ashbyhq.com/other/acme", "http://[bad", "https://example.com:99999999/x"],
)
def test_detect_none(url):
    assert detect_board(url) is None and detect_job(url) is None


def test_html_to_text():
    assert html_to_text("<head><title>x</title><style>a{}</style><body><h2>Hi</h2><ul><li><p>one</p></li><li>two</li></ul>a<br>b<script>z()</script>") == "Hi\n\n- one\n\n- two\n\na\nb"
    assert html_to_text(None) == "" and html_to_text("plain &amp; simple") == "plain & simple"


def test_page_info_reads_job_ld():
    ld = {"@graph": [{"@type": "JobPosting", "title": "SRE", "hiringOrganization": {"name": "Fernway"}, "datePosted": "2026-12-01",
                      "jobLocation": {"address": {"addressLocality": "Pune", "addressCountry": {"name": "India"}}}, "description": "<p>Hi</p>"}]}
    info = page_info(f'<title>t</title><script type="application/ld+json">{json.dumps(ld)}</script>')
    assert info == {"title": "SRE", "site": "Fernway", "location": "Pune, India", "posted_at": "2026-12-01", "description": "Hi"}
    assert page_info("<title> A  role </title><script type='application/ld+json'>{bad</script>")["title"] == "A role"


def test_iso_utc():
    assert iso_utc("2026-01-02") == "2026-01-02T00:00:00Z"
    assert iso_utc(True) == iso_utc(None) == iso_utc("soon") == iso_utc(10**20) == ""


def test_seed_file():
    seeds = json.loads((Path(smartrecruiters.__file__).parent / "seed_companies.json").read_text())
    assert 25 <= len(seeds) <= 40 and len({(s["ats"], s["token"]) for s in seeds}) == len(seeds)
    for seed in seeds:
        board = detect_board(seed["careers_url"])
        assert (board.ats, board.token) == (seed["ats"], seed["token"])
