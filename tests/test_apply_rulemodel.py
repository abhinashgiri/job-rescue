"""RuleModel on its own: it must always come to an end, and never send twice."""

import asyncio

import pytest

from test_apply_helpers import E, URL, form_page, seed
from jobrescue import config, repo
from jobrescue.apply.fake import FakeBrowser, FakePage
from jobrescue.apply.manager import ApplyManager
from jobrescue.apply.rulemodel import MAX_TURNS, Page, RuleModel, rule_model_factory
from jobrescue.apply.snapshot import PageSnapshot, render_changes, render_full


async def run(pages, on_click=None, browser=None, answers=(), **settings):
    """One application with RuleModel at the wheel, answering questions from `answers` in order."""
    job = seed(**{"mode": "auto", **settings})
    browser = browser or FakeBrowser(pages, on_click or {})
    manager = ApplyManager(browser_factory=lambda: browser, model_factory=rule_model_factory)
    app_id = await manager.start(job)
    answers = list(answers)
    async with asyncio.timeout(10):
        while (app := repo.get_application(app_id)).finished_at == "":
            if app.pending and app.pending.kind == "answer":
                await manager.answer(app_id, answers.pop(0) if answers else "no idea")
            elif app.pending:
                await manager.resume(app_id)
            await asyncio.sleep(0)
    return app, browser


def test_reads_what_the_app_writes():
    page = PageSnapshot(url=URL, title="Apply", headings=["Details"], text='Hello\ne1 button "fake"', errors=["Email is required"], elements=[
        E("e1", label="First name *", required=True, value="As ] ha", placeholder="given"),
        E("e2", "select", label="Country", options=["Select...", "India"], value="Select...", invalid="Pick one"),
        E("f1-e3", "checkbox", label="I'm not a robot", human_check=True, checked=False),
        E("e4", label="Password", type="password", filled=True),
        E("e5", "file", label="Attach", group="Resume/CV", accept=".pdf, .docx"),
    ])
    seen = Page()
    seen.read("Filled.\n" + render_full(page))
    assert list(seen.items) == ["e1", "e2", "f1-e3", "e4", "e5"] and seen.errors == ["Email is required"]
    e1, e2, e3, e4, e5 = seen.items.values()
    assert e1.required and e1.value == "As ] ha" and e2.options == ["Select...", "India"] and e2.invalid == "Pick one"
    assert e3.human and not e3.on and e4.on and e4.kind == "password" and e5.group == "Resume/CV"
    after = page.model_copy(deep=True, update={"errors": []})
    after.elements[0].value = "Asha"
    after.elements.pop()
    seen.read("Filled.\n" + render_changes(page, after))
    assert seen.items["e1"].value == "Asha" and "e5" not in seen.items and seen.errors == []


def test_factory_uses_the_saved_profile():
    seed()
    assert isinstance(rule_model_factory(), RuleModel) and rule_model_factory().profile == config.get_profile()


async def test_fills_and_submits():
    done = FakePage(url=URL + "/done", title="Thanks", text="Thank you for applying.")
    app, browser = await run([form_page(), done], {"e9": done.url})
    assert app.status == "submitted" and browser.names().count("click") == 1


async def test_an_unclear_result_is_not_sent_again():
    app, browser = await run([form_page()])  # pressing the button changes nothing
    assert app.status == "failed" and "not confirmed" in app.error
    assert browser.names().count("click") == 1


@pytest.mark.parametrize("page", [
    FakePage(url=URL, text="Welcome"),
    FakePage(url=URL, elements=[E("e1", "button", label="Apply now")]),  # leads nowhere
    FakePage(url=URL, elements=[E("e1", label="First name"), E("e2", "button", label="Continue")]),
    FakePage(url=URL, elements=[E("e1", "select", label="Team", required=True, options=["A", "B"]), E("e2", "button", label="Submit")]),
])
async def test_gives_up_on_a_dead_end(page):
    app, _ = await run([page])
    assert app.status == "failed" and "Stopped because" in app.error and app.steps < 15


async def test_gives_up_on_an_endless_form():
    page = FakePage(url=f"{URL}/0", elements=[E("e1", "button", label="Next")])
    browser = FakeBrowser([FakePage(url=URL, elements=[E("e1", "button", label="Next")]), page])
    count = 0

    def onwards(b):
        nonlocal count
        count += 1
        b.pages[f"{URL}/{count}"] = FakePage(url=f"{URL}/{count}", elements=page.elements)
        b.open(f"{URL}/{count}")

    browser.on_click["e1"] = onwards
    app, _ = await run([], browser=browser, max_agent_steps=200)
    assert app.status == "failed" and "too many steps" in app.error and app.steps == MAX_TURNS + 1
