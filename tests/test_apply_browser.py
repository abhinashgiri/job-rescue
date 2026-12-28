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
from jobrescue.apply.browser import BrowserClosed, BrowserError, PlaywrightSession, find_option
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


async def session(page):
    context = mock.create_autospec(BrowserContext, instance=True)
    context.pages = [page]
    chromium = mock.create_autospec(BrowserType, instance=True)
    chromium.launch_persistent_context.return_value = context
    s = PlaywrightSession()
    await s._launch(chromium)
    return s, context, chromium


async def test_launch_is_visible_and_plain():
    page, _ = make_page()
    s, context, chromium = await session(page)
    assert chromium.launch_persistent_context.await_args == mock.call(
        user_data_dir=config.browser_profile_dir(), headless=False, accept_downloads=False
    )
    context.on.assert_called_once_with("page", s._on_page)
    page.on.assert_called_once_with("dialog", s._on_dialog)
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
    with pytest.raises(BrowserError, match=expected) as err:
        await PlaywrightSession()._launch(chromium)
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
        s._on_page(tab)

    locator.click.side_effect = opens
    await s.click("e1")
    assert s.current_url() == tab.url
    tab.is_closed.return_value = True
    assert s.current_url() == page.url
    page.is_closed.return_value = True
    with pytest.raises(BrowserClosed):
        s.current_url()


async def test_a_tab_the_user_opened_is_not_followed():
    """The user opens their inbox for a code; the agent's next action belongs to the form."""
    page, _ = make_page()
    s, context, _ = await session(page)
    await s.snapshot()
    inbox, _ = make_page()
    inbox.url = "https://mail.example/inbox"
    context.pages = [page, inbox]
    s._on_page(inbox)
    await s.fill("e1", "Asha")
    assert s.current_url() == URL
    s._on_page(inbox)
    await s.press_key("Tab")
    assert s.current_url() == URL
    s._on_page(inbox)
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
