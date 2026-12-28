"""The browser behind a small protocol, and its Playwright implementation.

An ordinary, visible Chromium with a persistent profile. Nothing here hides that the
browser is automated and nothing tries to get past a human check: when a site wants a
person, the person does it in this window.
"""

from __future__ import annotations

import asyncio
import mimetypes
import os
import re
from pathlib import Path
from typing import Any, Optional, Protocol

from .. import config
from .snapshot import HUMAN_CHECK_HOSTS, PageSnapshot, script

ACTION_TIMEOUT_MS = 8_000
NAVIGATION_TIMEOUT_MS = 45_000
MAX_FRAMES = 12

INSTALL_HELP = (
    "The browser is not installed yet. Run `python -m playwright install chromium` once "
    "in the Job Rescue folder, then try again."
)


class BrowserError(RuntimeError):
    """An action failed; the message says what to do about it."""


class BrowserClosed(BrowserError):
    """The window or the browser is gone: the run cannot continue."""


CLOSED = "The browser was closed, or this application's tab in it."


class BrowserSession(Protocol):
    async def start(self) -> None: ...
    async def goto(self, url: str) -> None: ...
    async def snapshot(self) -> PageSnapshot: ...
    async def fill(self, ref: str, text: str) -> None: ...
    async def type_text(self, ref: str, text: str) -> None: ...
    async def select_option(self, ref: str, label_or_value: str) -> str: ...
    async def set_checked(self, ref: str, checked: bool) -> None: ...
    async def click(self, ref: str) -> None: ...
    async def press_key(self, key: str) -> None: ...
    async def upload(self, ref: str, path: Path, filename: str = "") -> None: ...
    async def scroll(self, direction: str) -> None: ...
    async def go_back(self) -> None: ...
    async def wait(self, seconds: float) -> None: ...
    async def screenshot(self, path: Path) -> None: ...
    async def bring_to_front(self, *, for_user: bool = False) -> None: ...
    def current_url(self) -> str: ...
    def take_dialogs(self) -> list[str]: ...
    async def close(self) -> None: ...


# Resolves once the DOM has been quiet for `quiet` ms, or after `cap` ms.
_QUIET_JS = """({quiet, cap}) => new Promise((resolve) => {
  let timer = null;
  const done = () => { observer.disconnect(); clearTimeout(timer); clearTimeout(limit); resolve(true); };
  const observer = new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(done, quiet); });
  observer.observe(document, { childList: true, subtree: true, attributes: true, characterData: true });
  const limit = setTimeout(done, cap);
  timer = setTimeout(done, quiet);
})"""

_OPTIONS_JS = """(el) => el.tagName === 'SELECT'
  ? Array.from(el.options).map((o) => ({
      label: (o.label || o.textContent || '').replace(/\\s+/g, ' ').trim(), value: o.value, disabled: o.disabled }))
  : null"""

# For boxes whose real input is hidden behind a styled label.
_CHECK_JS = """(el, want) => {
  const state = () => (el.tagName === 'INPUT' ? el.checked : el.getAttribute('aria-checked') === 'true');
  if (state() !== want) {
    const label = el.labels && el.labels[0];
    (label || el).click();
  }
  return state();
}"""

_IS_FILE_JS = "(el) => el.tagName === 'INPUT' && el.type === 'file'"


def _first_line(exc: BaseException) -> str:
    """Playwright appends a call log that can repeat typed text; keep the first line only."""
    text = str(getattr(exc, "message", "") or exc).strip()
    return text.splitlines()[0][:200] if text else type(exc).__name__


def _server_launch_options() -> dict[str, Any]:
    """Extra launch arguments for a container; empty for the local app."""
    options: dict[str, Any] = {}
    args: list[str] = []
    if os.environ.get("JOBRESCUE_CHROMIUM_NO_SANDBOX") == "1":
        # Containers usually withhold the kernel features Chromium's sandbox needs.
        options["chromium_sandbox"] = False
        args.append("--no-sandbox")
    if config.server_mode():
        # Fill the virtual display (deploy/entrypoint.sh); the page follows the window size.
        options["no_viewport"] = True
        args += ["--start-maximized", "--window-position=0,0", "--window-size=1280,900"]
    if args:
        options["args"] = args
    return options


class SharedBrowser:
    """The one Chromium window and its profile, shared by the applications that are open.

    It starts with the first session and closes when the last one is closed. Each session
    has a tab of its own. `front` is the tab shown to a person who has something to do in it;
    no other session may cover it until its own agent goes on.
    """

    def __init__(self) -> None:
        self._pw: Any = None
        self._context: Any = None
        self._sessions: list["PlaywrightSession"] = []
        self._lock = asyncio.Lock()  # a start must not meet the close of the last session
        self.front: Optional["PlaywrightSession"] = None

    def session(self) -> "PlaywrightSession":
        return PlaywrightSession(shared=self)

    async def _chromium(self) -> Any:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise BrowserError("Playwright is not installed. Run `pip install -r requirements.txt`.") from exc
        self._pw = await async_playwright().start()
        return self._pw.chromium

    async def join(self, session: "PlaywrightSession") -> None:
        """Give this session a tab, starting the browser if it is not running."""
        async with self._lock:
            page = None
            if self._context is not None:
                try:
                    page = await self._context.new_page()
                except Exception as exc:
                    if self._in_use():  # closing the browser would end the others
                        raise BrowserError(f"A new tab could not be opened: {_first_line(exc)}") from None
            if page is None:  # not started yet, or the user closed the window
                await self._stop()
                try:
                    page = await self._launch(await self._chromium())
                except BaseException:
                    await self._stop()
                    raise
            self._sessions.append(session)
            session.adopt(page)
        await self.keep_front(session)

    def _in_use(self) -> bool:
        return any(session.is_open() for session in self._sessions)

    async def leave(self, session: "PlaywrightSession", tabs: list[Any]) -> None:
        async with self._lock:
            if self.front is session:
                self.front = None
            if session not in self._sessions:
                return
            self._sessions.remove(session)
            if not self._in_use():
                await self._stop()
                return
            for tab in tabs:
                try:
                    if not tab.is_closed():
                        await asyncio.wait_for(tab.close(), 10)  # a stuck tab must not hold up the others
                except Exception:
                    pass  # already gone

    async def keep_front(self, session: "PlaywrightSession") -> None:
        """A new tab opens on top. Put back the one a person is working in, if there is one."""
        front = self.front
        if front is not None and front is not session and front.is_open():
            await front.raise_tab()

    async def _launch(self, chromium: Any) -> Any:
        try:
            context = await chromium.launch_persistent_context(
                user_data_dir=config.browser_profile_dir(),
                headless=False,
                accept_downloads=False,
                **_server_launch_options(),
            )
        except Exception as exc:
            text = str(exc)
            if "Executable doesn't exist" in text or "playwright install" in text:
                raise BrowserError(INSTALL_HELP) from None
            if "ProcessSingleton" in text or "already in use" in text:
                raise BrowserError(
                    "The Job Rescue browser is already open. Close it and try again."
                ) from None
            if "XServer" in text or "X server" in text or "DISPLAY" in text:
                raise BrowserError("Job Rescue needs a desktop screen to show the browser.") from None
            raise BrowserError(f"The browser could not start: {_first_line(exc)}") from None
        self._context = context
        context.set_default_timeout(ACTION_TIMEOUT_MS)
        context.on("close", lambda _context: self._gone(context))
        return context.pages[0] if context.pages else await context.new_page()

    def _gone(self, context: Any) -> None:
        if self._context is context:
            self._context = None

    async def _stop(self) -> None:
        context, pw = self._context, self._pw
        self._context = self._pw = None
        for stop in (context.close if context else None, pw.stop if pw else None):
            if stop is not None:
                try:
                    await stop()
                except Exception:
                    pass  # already gone, e.g. the user closed the window


class PlaywrightSession:
    """One application's tab, and the tabs its pages open. Never touches any other tab."""

    def __init__(self, *, shared: Optional[SharedBrowser] = None, quiet_ms: int = 350, settle_cap_ms: int = 2_500) -> None:
        self._shared = shared or SharedBrowser()  # on its own, it has the browser to itself
        self._quiet_ms = quiet_ms
        self._settle_cap_ms = settle_cap_ms
        self._page: Any = None
        self._tabs: list[Any] = []  # this session's own, oldest first
        self._opened: list[Any] = []  # tabs opened by the page since the last action
        self._dialogs: list[str] = []
        self._next_ref = 1
        self._frame_ids: list[Any] = []  # frames in the order first seen; index = ref prefix
        self._ref_frames: dict[str, Any] = {}  # prefixed ref -> frame

    # --- lifecycle -----------------------------------------------------------

    async def start(self) -> None:
        await self._shared.join(self)

    def adopt(self, page: Any) -> None:
        self._page = page
        self._watch(page)

    async def close(self) -> None:
        self._page = None
        await self._shared.leave(self, self._tabs)

    def is_open(self) -> bool:
        return self._page is not None and any(not p.is_closed() for p in self._tabs)

    def _watch(self, page: Any) -> None:
        self._tabs.append(page)
        page.on("dialog", self._on_dialog)
        page.on("popup", self._on_popup)

    def _on_popup(self, page: Any) -> None:
        # Unlike the context's "page" event this leaves out tabs that the user opened and
        # tabs of other applications.
        self._watch(page)
        self._opened.append(page)

    async def _on_dialog(self, dialog: Any) -> None:
        self._dialogs.append(f"{dialog.type}: {' '.join(str(dialog.message).split())[:300]}")
        try:
            await dialog.dismiss()
        except Exception:
            pass

    def take_dialogs(self) -> list[str]:
        dialogs, self._dialogs = self._dialogs, []
        return dialogs

    # --- helpers -------------------------------------------------------------

    def _current(self) -> Any:
        if self._page is None:
            raise BrowserClosed(CLOSED)
        if self._page.is_closed():
            alive = [p for p in self._tabs if not p.is_closed()]
            if not alive:
                raise BrowserClosed(CLOSED)
            self._page = alive[-1]
        return self._page

    def _raise(self, exc: Exception, what: str) -> None:
        """Turn a Playwright error into a BrowserError the model can act on."""
        if isinstance(exc, BrowserError):
            raise exc
        text = str(exc)
        if "has been closed" in text or "Target closed" in text or "Browser closed" in text:
            if not self.is_open():
                raise BrowserClosed(CLOSED) from None
        if "intercepts pointer events" in text:
            raise BrowserError(
                f"{what}: another element covers it, probably a banner, a menu or a pop-up. Close that first."
            ) from None
        if "not enabled" in text or "element is disabled" in text:
            raise BrowserError(f"{what}: it is disabled. Something else on the page must be done first.") from None
        if type(exc).__name__ == "TimeoutError":
            raise BrowserError(
                f"{what}: it did not become ready in time. Take a snapshot to see what the page looks like now."
            ) from None
        raise BrowserError(f"{what}: {_first_line(exc)}") from None

    async def _locate(self, ref: str) -> Any:
        page = self._current()
        self._opened.clear()  # only a tab that this action opens is followed, not one the user opened
        frame = self._ref_frames.get(ref)
        if frame is None or not re.fullmatch(r"(f\d+-)?e\d+", ref):
            raise BrowserError(f"There is no element {ref} on the page. Take a snapshot and use a ref from it.")
        bare = ref.split("-")[-1]
        try:
            root = page if frame is page.main_frame else frame
            locator = root.locator(f'[data-jr-ref="{bare}"]')
            count = await locator.count()
        except Exception as exc:
            self._raise(exc, f"Could not look up {ref}")
        if count == 0:
            raise BrowserError(f"Element {ref} is no longer on the page. Take a snapshot and use a current ref.")
        return locator.first

    async def _settle(self) -> None:
        """Wait for the page to load and go quiet. Never raises for a slow page."""
        await asyncio.sleep(0.15)  # a click needs a moment to start a navigation
        if self._follow_new_tab():
            await self._shared.keep_front(self)
        for _ in range(3):
            page = self._current()
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS / 3)
                await page.wait_for_load_state("load", timeout=4_000)
            except Exception:
                pass
            try:
                await asyncio.wait_for(
                    page.evaluate(_QUIET_JS, {"quiet": self._quiet_ms, "cap": self._settle_cap_ms}),
                    timeout=self._settle_cap_ms / 1000 + 2,
                )
            except Exception:
                # "Execution context was destroyed": the page navigated under us; go again.
                await asyncio.sleep(0.2)
                continue
            if not self._follow_new_tab():
                return
            await self._shared.keep_front(self)

    def _follow_new_tab(self) -> bool:
        fresh = [p for p in self._opened if not p.is_closed()]
        self._opened.clear()
        if fresh:
            self._page = fresh[-1]
        return bool(fresh)

    # --- actions -------------------------------------------------------------

    def current_url(self) -> str:
        return self._current().url

    async def goto(self, url: str) -> None:
        page = self._current()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
        except Exception as exc:
            self._raise(exc, "The page did not open")
        await self._settle()

    async def go_back(self) -> None:
        page = self._current()
        others = [p for p in self._tabs if p is not page and not p.is_closed()]
        try:
            before = page.url
            await page.go_back(wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
            if page.url == before and others:  # a tab with no history: return to the one that opened it
                await page.close()
                self._page = others[-1]
        except Exception as exc:
            self._raise(exc, "Could not go back")
        await self._settle()

    async def snapshot(self) -> PageSnapshot:
        page = self._current()
        if self._shared.front is self:
            self._shared.front = None  # the agent goes on here, so the person is done
        raw = None
        for attempt in range(3):
            try:
                raw = await page.evaluate(script(), {"start": self._next_ref})
                break
            except Exception as exc:
                if attempt == 2:
                    self._raise(exc, "Could not read the page")
                await self._settle()  # usually a navigation in progress
                page = self._current()
        self._next_ref = max(self._next_ref, int(raw.get("next", self._next_ref)))
        result = PageSnapshot.model_validate(raw)
        main = page.main_frame
        refs = {el.ref: main for el in result.elements}
        for frame in [f for f in page.frames if f is not main][:MAX_FRAMES]:
            merged = await self._read_frame(frame)
            if merged is None:
                continue
            url, data = merged
            prefix = f"f{self._frame_index(frame)}-"
            count = len(result.elements)
            result.merge_frame(data, url, prefix)
            refs.update({el.ref: frame for el in result.elements[count:]})
        self._ref_frames = refs
        return result

    def _frame_index(self, frame: Any) -> int:
        for i, known in enumerate(self._frame_ids, start=1):
            if known is frame:
                return i
        self._frame_ids.append(frame)
        return len(self._frame_ids)

    async def _read_frame(self, frame: Any) -> Optional[tuple[str, dict[str, Any]]]:
        try:
            url = frame.url or ""
            # Human-check frames are listed by their parent page and never entered.
            if frame.is_detached() or HUMAN_CHECK_HOSTS.search(url):
                return None
            holder = await frame.frame_element()
            if not await holder.is_visible():
                return None
            data = await asyncio.wait_for(frame.evaluate(script(), {"start": self._next_ref}), timeout=5)
        except Exception:
            return None  # a frame that cannot be read is simply not listed
        self._next_ref = max(self._next_ref, int(data.get("next", self._next_ref)))
        if not data.get("elements") and not data.get("text"):
            return None
        if not url.startswith(("http://", "https://")):
            parent = frame.parent_frame  # about:blank / srcdoc frames belong to their parent
            url = parent.url if parent is not None else ""
        return url, data

    async def fill(self, ref: str, text: str) -> None:
        locator = await self._locate(ref)
        try:
            await locator.fill(text)
        except Exception as exc:
            self._raise(exc, "Could not fill the field")
        await self._settle()

    async def type_text(self, ref: str, text: str) -> None:
        locator = await self._locate(ref)
        text = " ".join(text.split())  # a newline would press Enter
        try:
            await locator.click()
            try:
                await locator.fill("")
            except Exception:
                pass  # some comboboxes are not fillable; typing still works
            await locator.press_sequentially(text, delay=40, timeout=ACTION_TIMEOUT_MS + 80 * len(text))
        except Exception as exc:
            self._raise(exc, "Could not type into the field")
        await self._settle()

    async def select_option(self, ref: str, label_or_value: str) -> str:
        locator = await self._locate(ref)
        try:
            options = await locator.evaluate(_OPTIONS_JS)
        except Exception as exc:
            self._raise(exc, "Could not read the options")
        if options is None:
            raise BrowserError(
                "This is not a plain dropdown. Click it or use type_text, then click the option you want."
            )
        index = find_option(options, label_or_value)
        try:
            await locator.select_option(index=index)
        except Exception as exc:
            self._raise(exc, "Could not choose the option")
        await self._settle()
        return options[index]["label"] or options[index]["value"]

    async def set_checked(self, ref: str, checked: bool) -> None:
        locator = await self._locate(ref)
        try:
            await locator.set_checked(checked, timeout=3_000)
        except Exception:
            try:
                state = await locator.evaluate(_CHECK_JS, checked)
            except Exception as exc:
                self._raise(exc, "Could not change the box")
            if state is not checked:
                raise BrowserError(
                    "The box did not change. If it is a radio button, choose the other option instead."
                ) from None
        await self._settle()

    async def click(self, ref: str) -> None:
        locator = await self._locate(ref)
        try:
            await locator.click()
        except Exception as exc:
            self._raise(exc, "Could not click it")
        await self._settle()

    async def press_key(self, key: str) -> None:
        page = self._current()
        self._opened.clear()
        try:
            await page.keyboard.press(key)
        except Exception as exc:
            self._raise(exc, f"Could not press {key}")
        await self._settle()

    async def upload(self, ref: str, path: Path, filename: str = "") -> None:
        locator = await self._locate(ref)
        path = Path(path)
        name = filename or path.name
        files: Any = path
        if name != path.name:  # send the user's own file name, not the stored one
            kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
            files = {"name": name, "mimeType": kind, "buffer": path.read_bytes()}
        try:
            if await locator.evaluate(_IS_FILE_JS):
                await locator.set_input_files(files)
            else:
                async with self._current().expect_file_chooser(timeout=5_000) as chooser_info:
                    await locator.click()
                chooser = await chooser_info.value
                await chooser.set_files(files)
        except Exception as exc:
            self._raise(exc, "Could not attach the file")
        await self._settle()

    async def scroll(self, direction: str) -> None:
        page = self._current()
        code = {
            "down": "() => window.scrollBy(0, window.innerHeight * 0.8)",
            "up": "() => window.scrollBy(0, -window.innerHeight * 0.8)",
            "top": "() => window.scrollTo(0, 0)",
            "bottom": "() => window.scrollTo(0, document.documentElement.scrollHeight)",
        }.get(direction)
        if code is None:
            raise BrowserError(f"Unknown scroll direction {direction!r}.")
        try:
            await page.evaluate(code)
        except Exception as exc:
            self._raise(exc, "Could not scroll")
        await self._settle()

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        await self._settle()

    async def screenshot(self, path: Path) -> None:
        page = self._current()
        try:
            await page.screenshot(path=path, type="png", full_page=False)
        except Exception as exc:
            self._raise(exc, "Could not take a screenshot")

    async def bring_to_front(self, *, for_user: bool = False) -> None:
        """Show the agent's own tab, and stay on it whatever else was opened meanwhile.

        `for_user`: the user asked to see this application. Otherwise another tab that a
        person is working in stays on top."""
        self._opened.clear()
        self._current()  # raises when the tab is gone
        front = self._shared.front
        if not for_user and front is not None and front is not self and front.is_open():
            return
        self._shared.front = self
        await self.raise_tab()

    async def raise_tab(self) -> None:
        try:
            await self._current().bring_to_front()
        except Exception:
            pass


def find_option(options: list[dict[str, Any]], wanted: str) -> int:
    """Index of the option meant by `wanted`: exact label, exact value, then a unique partial match."""

    def norm(text: Any) -> str:
        return " ".join(str(text or "").split()).casefold()

    want = norm(wanted)
    usable = [(i, o) for i, o in enumerate(options) if not o.get("disabled")]
    for key in ("label", "value"):
        for i, option in usable:
            if want and norm(option.get(key)) == want:
                return i
    partial = [i for i, o in usable if want and want in norm(o.get("label"))]
    if len(partial) == 1:
        return partial[0]
    near = [options[i].get("label", "") for i in partial] or [o.get("label", "") for _, o in usable]
    shown = " | ".join(near[:60]) + (" | …" if len(near) > 60 else "")
    problem = "matches several options" if partial else "is not one of the options"
    raise BrowserError(f"{wanted!r} {problem}. Options: {shown}")
