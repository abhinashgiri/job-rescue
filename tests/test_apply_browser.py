"""PlaywrightSession against autospecced Playwright classes: a wrong method or argument
name fails here even though no browser runs."""

import asyncio
from unittest import mock

import pytest
from playwright.async_api import (
    BrowserContext, BrowserType, Dialog, ElementHandle, FileChooser, Frame, Keyboard, Locator, Page,
    Error as PlaywrightError, TimeoutError as PlaywrightTimeout,
)

from jobrescue import config
from jobrescue.apply import browser as browser_module
from jobrescue.apply.browser import BrowserClosed, BrowserError, PlaywrightSession, SharedBrowser, find_option
from jobrescue.apply.snapshot import script

URL = "https://boards.greenhouse.io/acme/jobs/1"


def raw(*refs, start=1, **kw):
    return {
        "url": URL, "title": "t", "elements": [{"ref": r, "kind": "text", "label": r} for r in refs],
        "next": start + len(refs), "text": "x", **kw,
    }


def make_page(refs=("e1",)):
    page = mock.create_autospec(Page, instance=True)
    page.url = URL
    page.is_closed.return_value = False
    page.keyboard = mock.create_autospec(Keyboard, instance=True)
    page.main_frame = mock.create_autospec(Frame, instance=True)
    page.frames = [page.main_frame]
    locator = mock.create_autospec(Locator, instance=True)
    locator.first = locator
    locator.count.return_value = 1
    page.locator.return_value = locator

    async def evaluate(expression, arg=None):
        return raw(*refs, start=arg["start"]) if expression == script() else True

    page.evaluate.side_effect = evaluate
    return page, locator


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(browser_module.asyncio, "sleep", lambda _s: real(0))


def shared_browser(*pages, more=()):
    """A SharedBrowser on a mocked Chromium that opens with `pages`; `more` are the next new tabs."""
    context = mock.create_autospec(BrowserContext, instance=True)
    context.pages = list(pages)
    context.new_page.side_effect = list(more)
    chromium = mock.create_autospec(BrowserType, instance=True)
    chromium.launch_persistent_context.return_value = context
    shared = SharedBrowser()
    shared._chromium = mock.AsyncMock(return_value=chromium)
    return shared, context, chromium


async def session(page):
    shared, context, chromium = shared_browser(page)
    s = shared.session()
    await s.start()
    return s, context, chromium


def popup(page, tab):
    """What Playwright does when `page` opens `tab`."""
    handler = next(c.args[1] for c in page.on.call_args_list if c.args[0] == "popup")
    handler(tab)


def closes(page):
    """page.close() makes is_closed() true, as it does for real."""
    async def close(**_kw):
        page.is_closed.return_value = True
    page.close.side_effect = close


async def test_launch_is_visible_and_plain():
    page, _ = make_page()
    s, context, chromium = await session(page)
    assert chromium.launch_persistent_context.await_args == mock.call(
        user_data_dir=config.browser_profile_dir(), headless=False, accept_downloads=False
    )
    assert [c.args[0] for c in context.on.call_args_list] == ["close"]
    assert page.on.call_args_list == [mock.call("dialog", s._on_dialog), mock.call("popup", s._on_popup)]
    await s.close()
    context.close.assert_awaited_once()
    with pytest.raises(BrowserClosed):
        s.current_url()


async def launch_kwargs():
    page, _ = make_page()
    _, _, chromium = await session(page)
    return chromium.launch_persistent_context.await_args.kwargs


WINDOW_ARGS = ["--start-maximized", "--window-position=0,0", "--window-size=1280,900"]
PLAIN = {"headless": False, "accept_downloads": False}


async def test_launch_in_the_server_container(monkeypatch):
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    monkeypatch.setenv("JOBRESCUE_CHROMIUM_NO_SANDBOX", "1")
    assert await launch_kwargs() == {
        **PLAIN, "user_data_dir": config.browser_profile_dir(),
        "chromium_sandbox": False, "no_viewport": True, "args": ["--no-sandbox", *WINDOW_ARGS],
    }


async def test_launch_in_server_mode_keeps_the_sandbox_unless_told(monkeypatch):
    monkeypatch.setenv("JOBRESCUE_MODE", "server")
    assert await launch_kwargs() == {
        **PLAIN, "user_data_dir": config.browser_profile_dir(), "no_viewport": True, "args": WINDOW_ARGS,
    }


async def test_no_sandbox_alone_changes_only_the_sandbox(monkeypatch):
    monkeypatch.setenv("JOBRESCUE_CHROMIUM_NO_SANDBOX", "1")
    assert await launch_kwargs() == {
        **PLAIN, "user_data_dir": config.browser_profile_dir(), "chromium_sandbox": False, "args": ["--no-sandbox"],
    }


@pytest.mark.parametrize("message,expected", [
    ("BrowserType.launch_persistent_context: Executable doesn't exist at /x/chrome", "playwright install chromium"),
    ("Missing X server or $DISPLAY", "desktop screen"),
    ("something odd\nCall log: ...", "something odd"),
])
async def test_launch_errors(message, expected):
    chromium = mock.create_autospec(BrowserType, instance=True)
    chromium.launch_persistent_context.side_effect = PlaywrightError(message)
    shared = SharedBrowser()
    shared._chromium = mock.AsyncMock(return_value=chromium)
    with pytest.raises(BrowserError, match=expected) as err:
        await PlaywrightSession(shared=shared).start()
    assert "Call log" not in str(err.value)


async def test_actions_call_playwright_correctly(tmp_path):
    page, locator = make_page()
    s, _, _ = await session(page)
    await s.goto(URL)
    snap = await s.snapshot()
    assert snap.get("e1") and s._next_ref == 2
    await s.fill("e1", "Asha")
    page.locator.assert_called_with('[data-jr-ref="e1"]')
    locator.fill.assert_awaited_with("Asha")
    await s.type_text("e1", "Pune\nIndia")
    assert locator.press_sequentially.await_args.args == ("Pune India",)
    locator.evaluate.return_value = [{"label": "India", "value": "IN", "disabled": False}]
    assert await s.select_option("e1", "india") == "India"
    locator.select_option.assert_awaited_with(index=0)
    await s.set_checked("e1", True)
    locator.set_checked.assert_awaited_with(True, timeout=3_000)
    await s.click("e1")
    await s.press_key("Tab")
    page.keyboard.press.assert_awaited_with("Tab")
    await s.scroll("down")
    await s.wait(1)
    await s.go_back()
    await s.bring_to_front()
    await s.screenshot(tmp_path / "a.png")
    page.screenshot.assert_awaited_with(path=tmp_path / "a.png", type="png", full_page=False)


async def test_hidden_checkbox_falls_back_to_its_label():
    page, locator = make_page()
    s, _, _ = await session(page)
    await s.snapshot()
    locator.set_checked.side_effect = PlaywrightTimeout("Timeout 3000ms exceeded.")
    locator.evaluate.return_value = True
    await s.set_checked("e1", True)
    locator.evaluate.return_value = True
    with pytest.raises(BrowserError):
        await s.set_checked("e1", False)


async def test_upload_direct_renamed_and_through_a_chooser(tmp_path):
    page, locator = make_page()
    s, _, _ = await session(page)
    await s.snapshot()
    path = tmp_path / "stored.pdf"
    path.write_bytes(b"pdf")
    locator.evaluate.return_value = True
    await s.upload("e1", path)
    locator.set_input_files.assert_awaited_with(path)
    await s.upload("e1", path, "Asha_Rao.pdf")
    locator.set_input_files.assert_awaited_with({"name": "Asha_Rao.pdf", "mimeType": "application/pdf", "buffer": b"pdf"})

    chooser = mock.create_autospec(FileChooser, instance=True)
    value = asyncio.get_running_loop().create_future()
    value.set_result(chooser)
    manager = mock.MagicMock()
    manager.__aenter__ = mock.AsyncMock(return_value=mock.Mock(value=value))
    manager.__aexit__ = mock.AsyncMock(return_value=False)
    page.expect_file_chooser.return_value = manager
    locator.evaluate.return_value = False
    await s.upload("e1", path)
    chooser.set_files.assert_awaited_with(path)


async def test_errors_are_actionable_and_never_repeat_typed_text():
    page, locator = make_page()
    s, _, _ = await session(page)
    await s.snapshot()
    locator.fill.side_effect = PlaywrightTimeout('Locator.fill: Timeout 8000ms exceeded.\nCall log:\n - fill("hunter2")')
    with pytest.raises(BrowserError) as err:
        await s.fill("e1", "hunter2")
    assert "hunter2" not in str(err.value) and err.value.__suppress_context__
    locator.click.side_effect = PlaywrightTimeout("Timeout\nCall log:\n - <div> intercepts pointer events")
    with pytest.raises(BrowserError, match="covers it"):
        await s.click("e1")
    locator.count.return_value = 0
    with pytest.raises(BrowserError, match="no longer"):
        await s.click("e1")
    with pytest.raises(BrowserError, match="no element"):
        await s.click('e1"] , x')


async def test_follows_a_new_tab_and_notices_a_closed_window():
    page, locator = make_page()
    s, context, _ = await session(page)
    await s.snapshot()
    tab, _ = make_page()
    tab.url = "https://boards.greenhouse.io/apply"

    async def opens(**_kw):
        context.pages = [page, tab]
        popup(page, tab)

    locator.click.side_effect = opens
    await s.click("e1")
    assert s.current_url() == tab.url
    tab.is_closed.return_value = True
    assert s.current_url() == page.url
    page.is_closed.return_value = True
    with pytest.raises(BrowserClosed):
        s.current_url()


async def test_a_tab_opened_while_the_user_was_there_is_not_followed():
    """The user opens a link on the page, or their inbox; the agent's next action belongs to the form."""
    page, _ = make_page()
    s, context, _ = await session(page)
    await s.snapshot()
    inbox, _ = make_page()
    inbox.url = "https://mail.example/inbox"
    context.pages = [page, inbox]
    popup(page, inbox)
    await s.fill("e1", "Asha")
    assert s.current_url() == URL
    popup(page, inbox)
    await s.press_key("Tab")
    assert s.current_url() == URL
    popup(page, inbox)
    await s.bring_to_front()
    page.bring_to_front.assert_awaited()
    await s.wait(1)
    assert s.current_url() == URL


async def test_dialogs_are_dismissed_and_reported():
    page, _ = make_page()
    s, _, _ = await session(page)
    dialog = mock.create_autospec(Dialog, instance=True)
    dialog.type, dialog.message = "confirm", "Leave?"
    await s._on_dialog(dialog)
    dialog.dismiss.assert_awaited_once_with()
    dialog.accept.assert_not_called()
    assert s.take_dialogs() == ["confirm: Leave?"] and s.take_dialogs() == []


async def test_frames_are_read_with_prefixes_and_human_checks_are_not_entered():
    page, _ = make_page()

    def frame(url, visible=True):
        f = mock.create_autospec(Frame, instance=True)
        f.url = url
        f.is_detached.return_value = False
        holder = mock.create_autospec(ElementHandle, instance=True)
        holder.is_visible.return_value = visible
        f.frame_element.return_value = holder

        async def evaluate(_expression, arg=None):
            return raw(f"e{arg['start']}", start=arg["start"])

        f.evaluate.side_effect = evaluate
        inner = mock.create_autospec(Locator, instance=True)
        inner.first, inner.count.return_value = inner, 1
        f.locator.return_value = inner
        return f, inner

    form, inner = frame("https://boards.greenhouse.io/embed/job_app")
    check, _ = frame("https://www.google.com/recaptcha/api2/anchor?k=1")
    hidden, _ = frame("https://ads.example/", visible=False)
    page.frames = [page.main_frame, check, hidden, form]
    s, _, _ = await session(page)
    snap = await s.snapshot()
    assert [e.ref for e in snap.elements] == ["e1", "f1-e2"]
    assert snap.get("f1-e2").frame_url == form.url
    check.evaluate.assert_not_called()
    hidden.evaluate.assert_not_called()
    await s.click("f1-e2")
    form.locator.assert_called_with('[data-jr-ref="e2"]')
    inner.click.assert_awaited_once_with()


def test_find_option():
    options = [{"label": "Select…", "value": "", "disabled": True}, {"label": "India", "value": "IN"},
               {"label": "Indonesia", "value": "ID"}, {"label": "Prefer not to say", "value": "x"}]
    assert find_option(options, "india") == 1 and find_option(options, "ID") == 2 and find_option(options, "not to say") == 3
    for bad in ("Ind", "France", ""):
        with pytest.raises(BrowserError):
            find_option(options, bad)


# --- one browser, one tab per application ---------------------------------------


async def test_each_application_gets_its_own_tab_and_the_last_one_closes_the_browser():
    (first, _), (second, _) = make_page(), make_page()
    closes(first), closes(second)
    shared, context, chromium = shared_browser(first, more=[second])
    a, b = shared.session(), shared.session()
    await a.start()
    await b.start()
    chromium.launch_persistent_context.assert_awaited_once()
    await a.goto(URL)
    first.goto.assert_awaited_once()
    second.goto.assert_not_called()
    second.url = "https://jobs.lever.co/other"
    assert (a.current_url(), b.current_url()) == (URL, second.url)

    await a.close()
    first.close.assert_awaited_once()
    context.close.assert_not_called()
    assert b.is_open()
    with pytest.raises(BrowserClosed):
        a.current_url()
    await b.close()
    context.close.assert_awaited_once()
    await b.close()  # harmless twice

    third, _ = make_page()
    context.pages = [third]
    c = shared.session()
    await c.start()  # started again on the next use
    assert chromium.launch_persistent_context.await_count == 2


async def test_a_closed_tab_never_falls_back_to_another_applications_tab():
    (first, _), (second, _) = make_page(), make_page()
    shared, context, _ = shared_browser(first, more=[second])
    a, b = shared.session(), shared.session()
    await a.start()
    await b.start()
    context.pages = [first, second]
    first.is_closed.return_value = True  # the user closed it
    with pytest.raises(BrowserClosed):
        a.current_url()
    assert b.current_url() == URL


async def test_the_tab_a_person_works_in_stays_on_top():
    (first, first_locator), (second, second_locator), (third, _) = make_page(), make_page(), make_page()
    shared, _, _ = shared_browser(first, more=[second, third])
    a, b, c = shared.session(), shared.session(), shared.session()
    await a.start()
    await a.bring_to_front()  # a human check on the first application
    assert first.bring_to_front.await_count == 1
    await b.start()  # a new tab opens on top, so the first is put back
    assert first.bring_to_front.await_count == 2
    await b.snapshot()
    popped, _ = make_page()

    async def opens(**_kw):
        popup(second, popped)

    second_locator.click.side_effect = opens
    await b.click("e1")
    assert first.bring_to_front.await_count == 3
    await b.bring_to_front()  # now the second one needs a person as well, but does not take over
    popped.bring_to_front.assert_not_called()
    await b.bring_to_front(for_user=True)  # the user opened it in the app
    popped.bring_to_front.assert_awaited_once()
    await c.start()
    assert popped.bring_to_front.await_count == 2 and first.bring_to_front.await_count == 3
    await b.snapshot()  # the agent goes on: nobody is working in it any more
    await a.bring_to_front()
    assert first.bring_to_front.await_count == 4


async def test_the_user_closed_the_window_and_the_next_application_starts_it_again():
    (first, _), (second, _) = make_page(), make_page()
    shared, context, chromium = shared_browser(first)
    a, b = shared.session(), shared.session()
    await a.start()
    first.is_closed.return_value = True
    gone = next(c.args[1] for c in context.on.call_args_list if c.args[0] == "close")
    gone(context)
    context.pages = [second]
    await b.start()
    assert chromium.launch_persistent_context.await_count == 2 and b.current_url() == URL
    await a.close()  # the dead one leaves the new browser alone
    assert b.is_open()


async def test_a_tab_that_cannot_open_does_not_close_the_others():
    first, _ = make_page()
    shared, context, _ = shared_browser(first, more=[PlaywrightError("Timeout\nCall log: x")])
    a, b = shared.session(), shared.session()
    await a.start()
    with pytest.raises(BrowserError, match="new tab could not be opened"):
        await b.start()
    await b.close()
    context.close.assert_not_called()
    assert a.is_open()
