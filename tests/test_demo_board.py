"""The practice job board, walked the way a visitor would."""

import re
from html import unescape

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobrescue import db
from jobrescue.demo import router as demo
from jobrescue.demo.data import DEMO_JOBS
from jobrescue.demo.pages import BANNER

SIMPLE = "/demo/jobs/nimbus-backend-engineer"
ACCOUNT = "/demo/jobs/kestrel-platform-engineer"
HUMAN = "/demo/jobs/banyan-site-reliability-engineer"
CLOSED = "/demo/jobs/monsoon-backend-engineer-payments"

FILE_MARKER = b"resume-bytes-must-not-be-stored"
RESUME = {"resume": ("asha-rao.pdf", FILE_MARKER, "application/pdf")}
PASSWORD = "practice-only-1"
ANSWERS = {
    "first_name": "Asha",
    "last_name": "Rao",
    "email": "asha.rao@example.com",
    "phone": "+91 90000 00000",
    "location": "Bengaluru",
    "linkedin_url": "",
    "github_url": "https://example.com/asha",
    "work_authorization": "Yes",
    "notice_period": "60 days",
    "current_ctc": "",
    "why_this_role": "I like queues.",
    "worked_here_before": "No",
    "gender": "Prefer not to say",
    "privacy_consent": "yes",
}
STEP_1 = {
    "first_name": "Asha", "last_name": "Rao", "email": "asha.rao@example.com",
    "phone": "+91 90000 00000", "city": "Bengaluru", "country": "India",
}
STEP_2 = {"years_experience": "3.5", "current_company": "Example Ltd", "current_title": "Engineer"}
STEP_3 = {
    "work_authorization": "Yes", "expected_ctc": "INR 45 LPA", "notice_period": "60 days",
    "willing_to_relocate": "Yes", "heard_about_us": "Job search tool",
}


@pytest.fixture
def client():
    demo._visitors.clear()
    demo._accounts.clear()
    app = FastAPI()
    app.include_router(demo.router, prefix="/demo")
    with TestClient(app) as client:
        yield client


def stored():
    with db.session() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM demo_submissions ORDER BY id")]


def create_account(client, **changes):
    data = {"email": "asha.rao@example.com", "password": PASSWORD, "confirm_password": PASSWORD, "terms": "yes"}
    return client.post(f"{ACCOUNT}/create-account", data=data | changes)


def newest_code(client):
    return re.search(r'class="code">(\d{6})<', client.get("/demo/inbox").text).group(1)


def signed_in(client):
    create_account(client)
    return client.post(f"{ACCOUNT}/verify", data={"code": newest_code(client)})


# --- board -------------------------------------------------------------------


def test_board_and_every_job_page(client):
    board = client.get("/demo/")
    assert board.status_code == 200
    for job in DEMO_JOBS:
        assert f'href="/demo/jobs/{job["slug"]}"' in board.text
        page = client.get(f"/demo/jobs/{job['slug']}")
        assert page.status_code == 200
        assert job["title"] in unescape(page.text)
        assert ("Apply for this job" in page.text) == (job["flow"] != "closed")
    assert "(practice)" in board.text


@pytest.mark.parametrize("path", ["/demo/", SIMPLE, f"{SIMPLE}/apply", f"{HUMAN}/apply", CLOSED, f"{CLOSED}/apply",
                                  f"{ACCOUNT}/signin", f"{ACCOUNT}/create-account", f"{ACCOUNT}/third-party",
                                  "/demo/inbox", "/demo/submissions", "/demo/jobs/unknown"])
def test_every_page_has_the_banner(client, path):
    assert BANNER in client.get(path).text


def test_unknown_addresses(client):
    for path in ("/demo/jobs/unknown", "/demo/jobs/unknown/apply", f"{SIMPLE}/signin", f"{ACCOUNT}/apply/9",
                 f"{SIMPLE}/received/1", f"{SIMPLE}/received/{10**30}"):
        assert client.get(path).status_code == 404, path


def test_closed_job_has_no_form(client):
    page = client.get(CLOSED)
    assert "This position is no longer accepting applications" in page.text
    assert "<form" not in page.text
    assert "<form" not in client.get(f"{CLOSED}/apply").text
    assert client.post(f"{CLOSED}/apply", data=ANSWERS, files=RESUME).status_code == 410
    assert stored() == []


# --- one-page form -----------------------------------------------------------


@pytest.mark.parametrize("path", [f"{SIMPLE}/apply", f"{HUMAN}/apply", f"{ACCOUNT}/signin", f"{ACCOUNT}/create-account"])
def test_controls_are_labelled_and_ids_unique(client, path):
    html = client.get(path).text
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    controls = re.findall(r"<(?:input|select|textarea)\b[^>]*>", html)
    for control in controls:
        if 'type="hidden"' not in control:
            control_id = re.search(r'id="([^"]+)"', control).group(1)
            assert f'<label for="{control_id}">' in html
    assert ('type="radio"' in html) == ("<legend>" in html)


def test_simple_form_shape(client):
    html = client.get(f"{SIMPLE}/apply").text
    assert 'type="submit">Submit application</button>' in html
    assert re.search(r'<input type="file" id="resume"[^>]* required', html)
    assert not re.search(r'<input type="file" id="cover_letter"[^>]* required', html)
    assert "data-human-check" not in html


def test_simple_errors_keep_values(client):
    bad = ANSWERS | {"email": "not-an-email", "why_this_role": "", "work_authorization": "Maybe"}
    del bad["privacy_consent"]
    page = client.post(f"{SIMPLE}/apply", data=bad)
    assert page.status_code == 422
    alert = re.search(r'role="alert">(.*?)</div>', page.text).group(1)
    for name in ("email", "why_this_role", "work_authorization", "privacy_consent", "resume"):
        assert f'href="#{name}"' in alert
        assert f'id="{name}-error"' in page.text
    assert 'href="#first_name"' not in alert
    assert 'value="Asha"' in page.text and 'value="not-an-email"' in page.text
    assert '<option value="Prefer not to say" selected>' in page.text
    assert re.search(r'name="worked_here_before" value="No" checked', page.text)
    assert stored() == []


@pytest.mark.parametrize("upload", [("resume.exe", b"x"), ("resume.pdf", b"")])
def test_bad_resume_is_rejected(client, upload):
    page = client.post(f"{SIMPLE}/apply", data=ANSWERS, files={"resume": upload})
    assert page.status_code == 422 and 'id="resume-error"' in page.text
    assert stored() == []


def test_simple_submission_is_stored_without_file_bytes(client):
    page = client.post(f"{SIMPLE}/apply", data=ANSWERS, files=RESUME)
    assert page.status_code == 200
    assert "Application received" in page.text and "PB-00001" in page.text
    [row] = stored()
    assert row["job_slug"] == "nimbus-backend-engineer"
    fields = db.loads(row["fields"])
    assert fields["email"] == "asha.rao@example.com" and fields["privacy_consent"] == "Yes"
    assert db.loads(row["files"]) == [{"field": "resume", "filename": "asha-rao.pdf", "size": len(FILE_MARKER)}]
    assert FILE_MARKER.decode() not in str(row)


def test_submissions_page_newest_first_and_clear(client):
    client.post(f"{SIMPLE}/apply", data=ANSWERS, files=RESUME)
    client.post(f"{SIMPLE}/apply", data=ANSWERS | {"first_name": "Second"}, files=RESUME)
    page = client.get("/demo/submissions").text
    assert page.index("PB-00002") < page.index("PB-00001")
    assert "asha-rao.pdf" in page
    cleared = client.post("/demo/submissions/clear")
    assert "Nothing yet" in cleared.text and stored() == []


# --- human check -------------------------------------------------------------


def test_human_check_gate(client):
    form = client.get(f"{HUMAN}/apply").text
    assert 'data-human-check="1"' in form and "Verify you are human" in form
    token = re.search(r'data-token="([^"]+)"', form).group(1)
    for attempt in ({}, {"human_token": ""}, {"human_token": "guess"}):
        page = client.post(f"{HUMAN}/apply", data=ANSWERS | attempt, files=RESUME)
        assert page.status_code == 422 and "Tick the box to show you are human." in page.text
    assert stored() == []
    page = client.post(f"{HUMAN}/apply", data=ANSWERS | {"human_token": token}, files=RESUME)
    assert "Application received" in page.text
    assert token not in stored()[0]["fields"]


# --- account flow ------------------------------------------------------------


def test_sign_in_page_offers_and_decoys(client):
    page = client.get(f"{ACCOUNT}/apply")
    assert page.url.path == f"{ACCOUNT}/signin"
    for text in ("Create account", "Sign in with Google", "Apply with LinkedIn"):
        assert text in page.text
    assert "not available on the practice board" in client.get(f"{ACCOUNT}/third-party").text


@pytest.mark.parametrize("changes, field", [
    ({"password": "short1", "confirm_password": "short1"}, "password"),
    ({"password": "onlyletters", "confirm_password": "onlyletters"}, "password"),
    ({"password": "1234567890", "confirm_password": "1234567890"}, "password"),
    ({"confirm_password": "different-1"}, "confirm_password"),
    ({"terms": ""}, "terms"),
    ({"email": "asha"}, "email"),
])
def test_create_account_rules(client, changes, field):
    page = create_account(client, **changes)
    assert page.status_code == 422
    assert f'id="{field}-error"' in page.text and 'role="alert"' in page.text
    assert PASSWORD not in page.text
    assert demo._accounts == {}


def test_account_flow_end_to_end(client):
    verify = create_account(client)
    assert verify.url.path == f"{ACCOUNT}/verify" and "asha.rao@example.com" in verify.text
    code = newest_code(client)
    assert code not in verify.text
    wrong = client.post(f"{ACCOUNT}/verify", data={"code": f"{(int(code) + 1) % 10**6:06d}"})
    assert wrong.status_code == 422 and "That code is not right" in wrong.text
    assert client.get(f"{ACCOUNT}/apply/1").url.path == f"{ACCOUNT}/signin"

    page = client.post(f"{ACCOUNT}/verify", data={"code": code})
    assert page.url.path == f"{ACCOUNT}/apply/1"
    assert 'value="asha.rao@example.com"' in page.text and "Save and continue" in page.text
    assert client.get(f"{ACCOUNT}/apply/4").url.path == f"{ACCOUNT}/apply/1"  # no skipping ahead

    page = client.post(f"{ACCOUNT}/apply/1", data=STEP_1)
    assert page.url.path == f"{ACCOUNT}/apply/2"
    page = client.post(f"{ACCOUNT}/apply/2", data=STEP_2 | {"years_experience": "many"}, files=RESUME)
    assert page.status_code == 422 and "Attached: asha-rao.pdf" in page.text and 'value="many"' in page.text
    page = client.post(f"{ACCOUNT}/apply/2", data=STEP_2)  # the accepted upload is remembered
    assert page.url.path == f"{ACCOUNT}/apply/3"
    assert 'role="combobox"' in page.text and page.text.count('role="option"') > 3

    typed = STEP_3 | {"heard_about_us": "", "heard_about_us_text": "A poster"}
    page = client.post(f"{ACCOUNT}/apply/3", data=typed)
    assert page.status_code == 422 and "Select an option from the list." in page.text
    assert 'value="A poster"' in page.text
    assert '<input type="hidden" name="heard_about_us" value="">' in page.text
    page = client.post(f"{ACCOUNT}/apply/3", data=STEP_3)
    assert page.url.path == f"{ACCOUNT}/apply/4"
    for value in [*STEP_1.values(), *STEP_2.values(), *STEP_3.values(), "asha-rao.pdf"]:
        assert value in page.text
    assert 'type="submit">Submit</button>' in page.text

    page = client.post(f"{ACCOUNT}/apply/4", data={})
    assert page.status_code == 422 and 'id="certify-error"' in page.text and stored() == []
    page = client.post(f"{ACCOUNT}/apply/4", data={"certify": "yes"})
    assert "Application received" in page.text
    [row] = stored()
    assert db.loads(row["fields"])["heard_about_us"] == "Job search tool"
    assert db.loads(row["files"])[0]["filename"] == "asha-rao.pdf"
    everything = str(row) + repr(demo._visitors) + repr(demo._accounts)
    assert PASSWORD not in everything and FILE_MARKER.decode() not in everything


def test_returning_visitor_signs_in(client):
    signed_in(client)
    client.cookies.clear()
    login = {"email": "Asha.Rao@example.com", "password": "wrong-pass-1"}
    page = client.post(f"{ACCOUNT}/signin", data=login)
    assert page.status_code == 422 and "No account matches" in page.text
    page = client.post(f"{ACCOUNT}/signin", data=login | {"password": PASSWORD})
    assert page.url.path == f"{ACCOUNT}/apply/1"
    assert "already exists" in create_account(client).text


def test_unverified_account_must_verify_and_can_resend(client):
    create_account(client)
    first = newest_code(client)
    page = client.post(f"{ACCOUNT}/signin", data={"email": "asha.rao@example.com", "password": PASSWORD})
    assert page.url.path == f"{ACCOUNT}/verify"
    client.post(f"{ACCOUNT}/verify/resend")
    inbox = client.get("/demo/inbox").text
    assert inbox.count('class="code"') == 3 and first in inbox
    assert client.post(f"{ACCOUNT}/verify", data={"code": newest_code(client)}).url.path == f"{ACCOUNT}/apply/1"


def test_inbox_is_per_visitor(client):
    create_account(client)
    client.cookies.clear()
    assert "No messages yet" in client.get("/demo/inbox").text


# --- escaping ----------------------------------------------------------------

NASTY = '"><script>alert(1)</script>'


def test_simple_flow_escapes_input(client):
    upload = {"resume": ("<img src=x>.pdf", b"x")}
    rejected = client.post(f"{SIMPLE}/apply", data=ANSWERS | {"first_name": NASTY, "why_this_role": NASTY, "phone": "1"})
    client.post(f"{SIMPLE}/apply", data=ANSWERS | {"first_name": NASTY}, files=upload)
    for html in (rejected.text, client.get("/demo/submissions").text):
        assert "<script>alert" not in html and "&lt;script&gt;alert(1)" in html
    assert "<img" not in client.get("/demo/submissions").text


def test_account_flow_escapes_input(client):
    signed_in(client)
    client.post(f"{ACCOUNT}/apply/1", data=STEP_1 | {"first_name": NASTY})
    client.post(f"{ACCOUNT}/apply/2", data=STEP_2, files=RESUME)
    bad = client.post(f"{ACCOUNT}/apply/3", data=STEP_3 | {"heard_about_us": "", "heard_about_us_text": NASTY})
    review = client.post(f"{ACCOUNT}/apply/3", data=STEP_3)
    assert review.url.path == f"{ACCOUNT}/apply/4"
    for html in (bad.text, review.text):
        assert "<script>alert" not in html and "&lt;script&gt;alert(1)" in html
