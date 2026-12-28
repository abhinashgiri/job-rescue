"""`BrowserSession` on top of jsdom_driver.mjs: a small stand-in for Chromium, for tests only.

One Node process per session, one JSON line per command. Element lookup, option matching and
snapshot parsing follow PlaywrightSession so that the tools above cannot tell the two apart.
The `user_*` methods are the person at the keyboard; `log` holds only what the agent did.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin

from jobrescue.apply import snapshot
from jobrescue.apply.browser import BrowserClosed, BrowserError, find_option
from jobrescue.apply.fake import PNG
from jobrescue.apply.snapshot import PageSnapshot

DRIVER = Path(__file__).with_name("jsdom_driver.mjs")
COMMAND_TIMEOUT = 30


def find_jsdom() -> Optional[Path]:
    for root in (os.environ.get("JSDOM_DIR"), "/tmp/fe-scratch"):
        for path in (Path(root), Path(root, "node_modules", "jsdom")) if root else ():
            manifest = path / "package.json"
            if manifest.is_file() and json.loads(manifest.read_text("utf-8")).get("name") == "jsdom":
                return path.resolve()
    return None


def why_unavailable() -> str:
    """Empty when the rig can run here, else the reason to skip."""
    if not shutil.which("node"):
        return "end-to-end tests need Node.js on the PATH"
    if not find_jsdom():
        return "end-to-end tests need jsdom: run `npm install jsdom` in any folder and set JSDOM_DIR to it"
    return ""


class JsdomBrowser:
    def __init__(self) -> None:
        self.log: list[tuple[str, str]] = []  # (what the agent did, label of the element)
        self.page_errors: list[str] = []  # uncaught errors of the page's own scripts
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.raised = 0
        self._process: Any = None
        self._lock = asyncio.Lock()
        self._url = "about:blank"
        self._dialogs: list[str] = []
        self._next_ref = 1

    # --- the wire --------------------------------------------------------------

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._process = await asyncio.create_subprocess_exec(
            shutil.which("node") or "node", str(DRIVER), str(find_jsdom()), str(Path(snapshot.__file__).with_name("snapshot.js")),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=32 * 1024 * 1024,
            env={"PATH": os.environ.get("PATH", "")},  # no proxy settings: it only talks to this computer
        )

    async def _send(self, op: str, **args: Any) -> Any:
        if self._process is None or self._process.returncode is not None:
            raise BrowserClosed("The browser was closed.")
        async with self._lock:
            self._process.stdin.write((json.dumps({"op": op, **args}) + "\n").encode())
            await self._process.stdin.drain()
            line = await asyncio.wait_for(self._process.stdout.readline(), COMMAND_TIMEOUT)
        if not line:
            raise BrowserClosed("The browser was closed.")
        reply = json.loads(line)
        self._url = reply["url"]
        self._dialogs += reply["dialogs"]
        self.page_errors += reply["page_errors"]
        if not reply["ok"]:
            raise BrowserError(reply["error"])
        return reply["result"]

    async def _act(self, op: str, ref: str, **args: Any) -> Any:
        result = await self._send(op, ref=ref, **args)
        self.log.append((op, result["label"]))
        return result

    async def close(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.returncode is None:
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()

    # --- BrowserSession ----------------------------------------------------------

    def current_url(self) -> str:
        if self._process is None:
            raise BrowserClosed("The browser was closed.")
        return self._url

    def take_dialogs(self) -> list[str]:
        dialogs, self._dialogs = self._dialogs, []
        return dialogs

    async def goto(self, url: str) -> None:
        self.log.append(("goto", url))
        await self._send("goto", url=url)

    async def go_back(self) -> None:
        self.log.append(("go_back", ""))
        await self._send("back")

    async def snapshot(self) -> PageSnapshot:
        raw = await self._send("snapshot", start=self._next_ref)
        self._next_ref = max(self._next_ref, int(raw["next"]))
        return PageSnapshot.model_validate(raw)

    async def fill(self, ref: str, text: str) -> None:
        await self._act("fill", ref, text=text)

    async def type_text(self, ref: str, text: str) -> None:
        await self._act("type", ref, text=" ".join(text.split()))

    async def select_option(self, ref: str, label_or_value: str) -> str:
        options = await self._send("options", ref=ref)
        if options is None:
            raise BrowserError("This is not a plain dropdown. Click it or use type_text, then click the option you want.")
        index = find_option(options, label_or_value)
        await self._act("choose", ref, index=index)
        return options[index]["label"] or options[index]["value"]

    async def set_checked(self, ref: str, checked: bool) -> None:
        await self._act("check", ref, checked=checked)

    async def click(self, ref: str) -> None:
        await self._act("click", ref)

    async def press_key(self, key: str) -> None:
        self.log.append(("key", key))
        await self._send("key", key=key)

    async def upload(self, ref: str, path: Path, filename: str = "") -> None:
        await self._act("upload", ref, path=str(path), name=filename)

    async def scroll(self, direction: str) -> None:
        self.log.append(("scroll", direction))

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def screenshot(self, path: Path) -> None:
        Path(path).write_bytes(PNG)  # nothing is painted here; the file only has to be a picture

    async def bring_to_front(self, *, for_user: bool = False) -> None:
        self.raised += for_user  # there is no window to show; the test only checks who was asked for

    # --- the person at the keyboard (call these from another thread) -----------------

    def _by_user(self, op: str, **args: Any) -> Any:
        assert self.loop is not None
        return asyncio.run_coroutine_threadsafe(self._send(op, **args), self.loop).result(COMMAND_TIMEOUT)

    def user_fill(self, selector: str, text: str) -> None:
        self._by_user("fill", selector=selector, text=text)

    def user_click(self, selector: str) -> None:
        self._by_user("click", selector=selector)

    def user_script(self, code: str) -> Any:
        return self._by_user("script", code=code)

    def user_reads(self, path: str) -> str:
        """The text of another page, opened in a second tab of this same browser."""
        return self._by_user("read", url=urljoin(self._url, path))["text"]

    @property
    def url(self) -> str:
        return self._url

    def did(self, op: str) -> list[str]:
        return [label for what, label in self.log if what == op]
