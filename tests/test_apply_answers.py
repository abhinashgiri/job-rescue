"""Which remembered answers count for which job."""

import pytest

from test_apply_helpers import E, READY, ask, ended, fill_calls, form_page, make, result_texts, seed, until
from jobrescue import config, db, repo
from jobrescue.apply import secrets_tool
from jobrescue.apply.answerscope import company_scope, is_about_employer
from jobrescue.apply.prompts import relevant_answers, sign_in_note
from jobrescue.models import Answer

OTHER = "https://jobs.lever.co/zenith/1"
CONSENT = "I agree to the processing of my personal data"
TICK = ("set_checked", {"ref": "e4", "checked": True, "source": "answer_bank"})


@pytest.mark.parametrize("question", [
    "Have you worked at this company before?", "Have you previously applied here?", "Do you know anyone at Acme?",
    "Were you referred by a current employee?", "How did you hear about us?", "How did you hear about this job?",
    "Why do you want to work here?", "What interests you about this role?", "Have you ever interviewed with Acme, Inc.?",
    "Are you a former employee?", "Are you related to anyone who works for the company?", "Employee referral", "Source",
    "Do you have a relative working at Acme?", "Why Acme?", "Referrer’s name",
    # not sure, so the safe side
    "Can you commute to our office in Pune?", "Are you authorized to work where this job is located?",
])
def test_questions_about_one_employer(question):
    assert is_about_employer([question], "Acme")


@pytest.mark.parametrize("question", [
    "Are you legally authorized to work in India?", "Will you now or in the future require sponsorship for an employment visa?",
    "Notice period", "Current CTC", "Expected salary", "Are you willing to relocate?", "Gender", "Veteran status",
    "Race / ethnicity", "Earliest start date", "How many years of professional experience do you have?",
    "Do you have a valid passport?", "Are you currently employed?", "Do you have experience working with Kubernetes?",
    "Current employer", "LinkedIn", "",
])
def test_questions_about_the_person(question):
    assert not is_about_employer([question], "Acme")


def test_claudes_own_phrasing_may_name_the_company():
    assert not is_about_employer(["Notice period"], "Acme", spoken="Acme asks for your notice period. What is it?")
    assert is_about_employer(["Relationship"], "Acme", spoken="Do you know anyone who works at Acme?")


def test_company_names_are_compared_without_their_legal_form():
    assert company_scope("Acme, Inc.") == company_scope(" ACME ") == "company:acme"
    assert company_scope("Acme Labs Pvt. Ltd.") == "company:acme labs" != company_scope("Acme")
    assert company_scope("") == "" and company_scope("Limited") == "company:limited"


def job_elsewhere(company="Zenith"):
    seed(url=OTHER, dry_run=True)
    with db.session() as conn:
        conn.execute("UPDATE jobs SET company = ? WHERE url = ?", (company, OTHER))
        return conn.execute("SELECT id FROM jobs WHERE url = ?", (OTHER,)).fetchone()[0]


async def test_an_answer_about_the_employer_is_reused_there_and_nowhere_else():
    question = ask("Have you worked at Acme before?", "Have you worked at this company before? *")
    job = seed(dry_run=True)
    manager, _, _ = make([form_page()], [question, fill_calls(), READY])
    app_id = await manager.start(job)
    app = await until(app_id, "needs_answer")
    assert app.pending.remember_scope == "company:acme"
    await manager.answer(app_id, "Yes, in 2020", remember=True)
    await ended(manager, app_id)
    saved = repo.list_answers()[0]
    assert (saved.question, saved.scope) == ("Have you worked at this company before?", "company:acme")

    manager, _, model = make([form_page()], [question, fill_calls(), READY])
    assert (await ended(manager, await manager.start(job))).status == "filled_not_submitted"  # not asked again
    assert "Yes, in 2020" in result_texts(model)[0]
    assert "only for applications to this company" in model.requests[0]["messages"][0]["content"][0]["text"]

    manager, _, model = make([form_page(url=OTHER)], [question, fill_calls(), READY])
    app_id = await manager.start(job_elsewhere())
    await until(app_id, "needs_answer")
    assert "in 2020" not in repr(model.requests)
    await manager.cancel(app_id)


async def test_an_old_answer_saved_for_everywhere_does_not_answer_for_a_new_employer():
    repo.add_answer("How did you hear about us?", "From a friend at Acme")
    repo.add_answer("Notice period", "60 days")
    job = seed(dry_run=True)
    manager, _, model = make([form_page()], [ask("How did you hear about us?", "How did you hear about us?")])
    app_id = await manager.start(job)
    await until(app_id, "needs_answer")
    assert "friend at Acme" not in repr(model.requests) and "- Notice period: 60 days" in repr(model.requests)
    await manager.cancel(app_id)


async def test_the_apps_own_questions_are_never_remembered():
    from test_apply_agent import SECRET, account_page
    manager, _, _ = make([account_page()], [SECRET])
    app_id = await manager.start(seed(dry_run=True))
    app = await until(app_id, "needs_answer")
    assert app.pending.remember_scope == ""
    await manager.answer(app_id, "No, stop here", remember=True)
    await ended(manager, app_id)
    assert repo.list_answers() == []


# --- consent ----------------------------------------------------------------------


def consent_page():
    return form_page(E("e4", "checkbox", label=CONSENT, checked=False, required=True), url=OTHER)


async def test_by_default_a_yes_counts_only_on_its_own_site():
    repo.add_answer(CONSENT, "Yes", scope="boards.greenhouse.io")
    manager, browser, model = make([consent_page()], [TICK, ask("May I?", CONSENT, ["Yes", "No"], True)])
    app_id = await manager.start(job_elsewhere())
    app = await until(app_id, "needs_answer")
    assert model.results()[0]["is_error"] and app.pending.remember_scope == "jobs.lever.co"
    assert f"- {CONSENT}" not in model.requests[0]["messages"][0]["content"][0]["text"]
    assert "set_checked" not in browser.names()
    await manager.cancel(app_id)


@pytest.mark.parametrize("through_a_question", [False, True])
async def test_same_wording_reuses_a_yes_and_the_review_lists_it(through_a_question):
    repo.add_answer(CONSENT, "Yes", scope="boards.greenhouse.io")
    job = job_elsewhere()
    config.save_settings(config.get_settings().model_copy(update={"consent_reuse": "same_wording", "dry_run": False}))
    first = [ask("May I?", CONSENT + ".", ["Yes", "No"], True)] if through_a_question else []
    manager, browser, model = make([consent_page()], [*first, TICK, fill_calls(), READY])
    app_id = await manager.start(job)
    app = await until(app_id, "ready_to_submit")
    assert ("set_checked", "e4", True) in browser.actions
    assert f'Consents reused from your earlier yes:\n- "{CONSENT}" (your yes was given on boards.greenhouse.io)' in app.pending.prompt
    assert app.pending.prompt.count("your yes was given on") == 1  # listed once, however often it was needed
    assert "counts on any site that uses exactly these words" in model.requests[0]["messages"][0]["content"][0]["text"]
    await manager.cancel(app_id)


@pytest.mark.parametrize("saved", [
    [("Yes", "boards.greenhouse.io", CONSENT + " by partners")],  # other words
    [("No", "boards.greenhouse.io", CONSENT)],
    [("Yes", "global", CONSENT)],  # a consent is never saved for everywhere; one that was edited there does not count
    [("Yes", "boards.greenhouse.io", CONSENT), ("No", "jobs.lever.co", CONSENT)],  # this site's own answer wins
])
async def test_same_wording_needs_a_yes_to_exactly_these_words(saved):
    for answer, scope, question in saved:
        repo.add_answer(question, answer, scope=scope)
    job = job_elsewhere()
    config.save_settings(config.get_settings().model_copy(update={"consent_reuse": "same_wording"}))
    manager, browser, model = make([consent_page()], [TICK, ("finish", {"outcome": "blocked", "summary": "No consent."})])
    await ended(manager, await manager.start(job))
    assert model.results()[0]["is_error"] and "set_checked" not in browser.names()


def test_relevant_answers():
    def a(question, scope, answer="Yes"):
        return Answer(question=question, answer=answer, scope=scope)

    notice, heard = a("Notice period", "global", "60 days"), a("How did you hear about us?", "global", "LinkedIn")
    here, there = a("Worked here before?", "company:acme"), a("Worked here before?", "company:zenith")
    yes, no = a(CONSENT, "x.example"), a(CONSENT, "y.example", "No")
    everything = [notice, heard, here, there, yes, no]
    assert relevant_answers(everything, {"x.example"}, "Acme Inc") == [notice, here, yes]
    assert relevant_answers(everything, set(), "Acme", any_site=True) == [notice, here, yes]
    assert relevant_answers(everything, set()) == [notice]


# --- the stored password -----------------------------------------------------------


async def test_claude_is_told_whether_a_password_is_stored():
    host = "boards.greenhouse.io"
    assert "no password stored" in sign_in_note(host)
    password, _ = secrets_tool.site_password(host, "asha.rao@example.com")
    manager, _, model = make([form_page()], [fill_calls(), READY])
    await ended(manager, await manager.start(seed(dry_run=True)))
    text = model.requests[0]["messages"][0]["content"][0]["text"]
    assert f"already has a password for {host}" in text and "register again" in text
    assert password not in repr(model.requests) and "already has a password" not in repr(model.requests[0]["system"])
