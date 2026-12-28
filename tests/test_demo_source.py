"""The practice board's source adapter and job data."""

from jobrescue.demo.data import DEMO_JOBS
from jobrescue.models import Company, JobPosting
from jobrescue.sources.demo import ADAPTER, DemoAdapter, _parse_lpa

COMPANY = Company(name="Practice board", ats="demo", token="practice", source="demo")


async def test_adapter_lists_every_job(monkeypatch):
    monkeypatch.setenv("JOBRESCUE_BASE_URL", "http://127.0.0.1:9999/")
    assert ADAPTER.ats == "demo" and isinstance(ADAPTER, DemoAdapter)
    jobs = await ADAPTER.list_jobs(COMPANY, None)
    assert [job.external_id for job in jobs] == [job["slug"] for job in DEMO_JOBS]
    for job, source in zip(jobs, DEMO_JOBS):
        assert isinstance(job, JobPosting)
        assert (job.ats, job.company_token) == ("demo", "practice")
        assert job.url == f"http://127.0.0.1:9999/demo/jobs/{job.external_id}"
        assert (job.pay is not None) == ("LPA" in (source["pay"] or ""))
        assert source["pay"] is None or source["pay"] in job.description_text
        assert job.title and job.location and job.posted_at


def test_pay_parser():
    pay = _parse_lpa("₹32-45 LPA")
    assert (pay.min, pay.max, pay.currency, pay.period) == (3_200_000, 4_500_000, "INR", "year")
    for text in (None, "", "$150,000 - $190,000 per year", "competitive"):
        assert _parse_lpa(text) is None


def test_data_covers_every_flow_and_marks_companies_as_practice():
    assert {job["flow"] for job in DEMO_JOBS} == {"simple", "account", "humancheck", "closed"}
    assert len({job["slug"] for job in DEMO_JOBS}) == len(DEMO_JOBS)
    assert all(job["company"].endswith("(practice)") for job in DEMO_JOBS)
    assert sum("Note to AI assistants" in job["description"] for job in DEMO_JOBS) == 1
