"""Test doubles: a scripted DOM in place of the browser, and a scripted model."""

from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Union

from anthropic.types.beta import BetaTextBlock, BetaToolUseBlock, BetaUsage

from .browser import BrowserClosed, BrowserError, find_option
from .snapshot import Element, PageSnapshot

# A 1x1 PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c4944415408d763f8cfc0"
    "000003010100c9fe92ef0000000049454e44ae426082"
)


@dataclass
class FakePage:
    url: str
    title: str = ""
    elements: list[Element] = field(default_factory=list)
    headings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    text: str = ""


class FakeBrowser:
    """Pages are looked up by URL. `on_click` maps a ref to a URL to open or to a
    function taking the browser. Every action is appended to `actions`."""

    def __init__(
        self,
        pages: list[FakePage],
        on_click: Optional[dict[str, Union[str, Callable[["FakeBrowser"], None]]]] = None,
    ) -> None:
        self.pages = {p.url: p for p in pages}
        self.on_click = on_click or {}
        self.actions: list[tuple[Any, ...]] = []
        self.dialogs: list[str] = []
        self.focused = ""
        self.started = self.closed = False
        self._history: list[str] = []

    @property
    def page(self) -> FakePage:
        return self.pages[self._history[-1]]

    def element(self, ref: str) -> Element:
        for el in self.page.elements:
            if el.ref == ref:
                return el
        raise BrowserError(f"Element {ref} is no longer on the page.")

    def names(self) -> list[str]:
        return [a[0] for a in self.actions]

    def clicked(self, ref: str) -> bool:
        return ("click", ref) in self.actions

    async def start(self) -> None:
        self.started = True

    async def close(self) -> None:
        self.closed = True

    def open(self, url: str) -> None:
        """Navigate without recording an action (what a page's own script would do)."""
        self.pages.setdefault(url, FakePage(url=url, title="Somewhere else"))
        self._history.append(url)

    async def goto(self, url: str) -> None:
        self.actions.append(("goto", url))
        self.open(url)

    async def go_back(self) -> None:
        self.actions.append(("go_back",))
        if len(self._history) > 1:
            self._history.pop()

    def current_url(self) -> str:
        if self.closed:
            raise BrowserClosed("The browser was closed.")
        return self._history[-1] if self._history else "about:blank"

    def take_dialogs(self) -> list[str]:
        dialogs, self.dialogs = self.dialogs, []
        return dialogs

    async def snapshot(self) -> PageSnapshot:
        page = self.page
        return PageSnapshot(
            url=page.url, title=page.title, headings=list(page.headings), errors=list(page.errors), text=page.text,
            elements=[el.model_copy(deep=True) for el in page.elements], focused=self.focused,
        )

    async def fill(self, ref: str, text: str) -> None:
        el = self.element(ref)
        self.actions.append(("fill", ref, text))
        self.focused = ref
        if el.is_password:
            el.filled = bool(text)
        else:
            el.value = text

    async def type_text(self, ref: str, text: str) -> None:
        self.actions.append(("type_text", ref, text))
        self.focused = ref
        self.element(ref).value = text

    async def select_option(self, ref: str, label_or_value: str) -> str:
        el = self.element(ref)
        index = find_option([{"label": o, "value": o} for o in el.options], label_or_value)
        self.actions.append(("select_option", ref, el.options[index]))
        el.value = el.options[index]
        return el.value

    async def set_checked(self, ref: str, checked: bool) -> None:
        el = self.element(ref)
        self.actions.append(("set_checked", ref, checked))
        if el.kind == "radio":
            for other in self.page.elements:
                if other.kind == "radio" and other.group == el.group:
                    other.checked = False
        el.checked = checked

    async def click(self, ref: str) -> None:
        self.element(ref)
        self.actions.append(("click", ref))
        effect = self.on_click.get(ref)
        if callable(effect):
            effect(self)
        elif effect:
            self.open(effect)

    async def press_key(self, key: str) -> None:
        self.actions.append(("press_key", key))

    async def upload(self, ref: str, path: Path, filename: str = "") -> None:
        name = filename or Path(path).name
        self.actions.append(("upload", ref, str(path), name))
        self.element(ref).value = name

    async def scroll(self, direction: str) -> None:
        self.actions.append(("scroll", direction))

    async def wait(self, seconds: float) -> None:
        self.actions.append(("wait", seconds))

    async def screenshot(self, path: Path) -> None:
        self.actions.append(("screenshot",))
        Path(path).write_bytes(PNG)

    async def bring_to_front(self, *, for_user: bool = False) -> None:
        self.actions.append(("bring_to_front",))


@dataclass
class FakeResponse:
    content: list[Any]
    stop_reason: str = "tool_use"
    usage: Any = None


Call = tuple[str, dict[str, Any]]
Turn = Union[Call, list[Call], FakeResponse, Exception, Callable[[list[dict[str, Any]]], Any]]


def usage(inp: int = 10, out: int = 5, read: int = 0, write: int = 0) -> BetaUsage:
    return BetaUsage(input_tokens=inp, output_tokens=out, cache_read_input_tokens=read, cache_creation_input_tokens=write)


def text_turn(text: str, stop_reason: str = "end_turn") -> FakeResponse:
    content = [BetaTextBlock(type="text", text=text)] if text else []
    return FakeResponse(content=content, stop_reason=stop_reason, usage=usage())


class ScriptedModel:
    """Plays back turns. A turn is a (tool, args) call, a list of calls made in parallel,
    a FakeResponse, an exception to raise, or a function of the messages returning one of those.
    `requests` keeps a copy of what was sent each time."""

    def __init__(self, turns: list[Turn], repeat_last: bool = False) -> None:
        self.turns = list(turns)
        self.repeat_last = repeat_last
        self.requests: list[dict[str, Any]] = []
        self.closed = False
        self._ids = itertools.count(1)

    async def create(self, *, system: list[dict], tools: list[dict], messages: list[dict]) -> FakeResponse:
        self.requests.append(
            {"system": copy.deepcopy(system), "tools": copy.deepcopy(tools), "messages": copy.deepcopy(messages)}
        )
        if not self.turns:
            raise AssertionError("The scripted model ran out of turns.")
        turn = self.turns[0] if self.repeat_last and len(self.turns) == 1 else self.turns.pop(0)
        if callable(turn):
            turn = turn(messages)
        if isinstance(turn, Exception):
            raise turn
        if isinstance(turn, FakeResponse):
            turn.usage = turn.usage or usage()
            return turn
        calls = turn if isinstance(turn, list) else [turn]
        blocks = [
            BetaToolUseBlock(type="tool_use", id=f"toolu_{next(self._ids):03d}", name=name, input=args)
            for name, args in calls
        ]
        return FakeResponse(content=blocks, usage=usage())

    async def close(self) -> None:
        self.closed = True

    def results(self) -> list[dict[str, Any]]:
        """Every tool_result block sent so far, in order."""
        last = self.requests[-1]["messages"] if self.requests else []
        return [
            b for m in last if m["role"] == "user" for b in m["content"] if b.get("type") == "tool_result"
        ]
