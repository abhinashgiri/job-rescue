"""HTML -> plain text with the standard library, plus page metadata for pasted URLs."""

from __future__ import annotations

import json
import re
from html import unescape
from html.parser import HTMLParser
from typing import Any

_SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "head", "nav", "select"}
_BLOCK = {
    "p", "div", "section", "article", "header", "footer", "main", "aside", "ul", "ol", "table", "tr", "form",
    "blockquote", "pre", "dl", "dt", "dd", "hr", "h1", "h2", "h3", "h4", "h5", "h6",
}
_PARAGRAPH = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "section", "article", "blockquote"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.append(tag)
            return
        if tag in _SKIP:
            self.skip.append(tag)
        elif tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BLOCK:
            self.parts.append("\n\n" if tag in _PARAGRAPH else "\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        if tag not in _SKIP:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        if tag in _BLOCK:
            self.parts.append("\n\n" if tag in _PARAGRAPH else "\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(re.sub(r"\s+", " ", data))


def tidy(value: str) -> str:
    """Trim every line, drop empty bullets, keep at most one blank line in a row."""
    lines = [re.sub(r"[ \t\xa0\u200b]+", " ", line).strip() for line in value.replace("\r", "\n").split("\n")]
    lines = [line for line in lines if line != "-"]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def html_to_text(markup: Any) -> str:
    if not isinstance(markup, str) or not markup.strip():
        return ""
    # Bullets whose text sits in a nested block should stay on the bullet's line.
    markup = re.sub(r"(<li\b[^>]*>)\s*(?:<(?:p|div)\b[^>]*>\s*)+", r"\1", markup, flags=re.I)
    # A page that never closes <head> must not lose its whole body.
    markup = re.sub(r"<body\b", "</head><body", markup, flags=re.I)
    parser = _TextExtractor()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # malformed markup: a plain tag strip is better than nothing
        return tidy(unescape(re.sub(r"<[^>]+>", " ", markup)))
    return tidy("".join(parser.parts))


def escaped_html_to_text(markup: Any) -> str:
    """For APIs that entity-escape the HTML itself (Greenhouse `content`)."""
    return html_to_text(unescape(markup)) if isinstance(markup, str) else ""


class _MetaExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: dict[str, str] = {}
        self.ld: list[str] = []
        self._in = ""

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "title" and not self.title:
            self._in = "title"
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in = "ld"
            self.ld.append("")
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, " ".join(a["content"].split()))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("title", "script"):
            self._in = ""

    def handle_data(self, data: str) -> None:
        if self._in == "title":
            self.title += data
        elif self._in == "ld":
            self.ld[-1] += data


def _job_ld(blocks: list[str]) -> dict[str, Any]:
    """The schema.org JobPosting object embedded in a page, if there is one."""
    for block in blocks:
        try:
            data = json.loads(block)
        except ValueError:
            continue
        items = data if isinstance(data, list) else [data]
        for item in list(items):
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                items = items + item["@graph"]
        for item in items:
            if isinstance(item, dict) and item.get("@type") in ("JobPosting", ["JobPosting"]):
                return item
    return {}


def page_info(markup: str) -> dict[str, str]:
    """title, site, location, posted_at and description as far as the page states them."""
    parser = _MetaExtractor()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:
        pass
    ld = _job_ld(parser.ld)

    def string(value: Any) -> str:
        return " ".join(value.split()) if isinstance(value, str) else ""

    org = ld.get("hiringOrganization")
    places = ld.get("jobLocation")
    names = []
    for place in places if isinstance(places, list) else [places]:
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, dict):
            country = address.get("addressCountry")
            country = country.get("name") if isinstance(country, dict) else country
            parts = [string(p) for p in (address.get("addressLocality"), address.get("addressRegion"), country)]
            names.append(", ".join(p for p in parts if p))
        elif isinstance(address, str):
            names.append(string(address))
    if ld.get("jobLocationType") == "TELECOMMUTE":
        names.insert(0, "Remote")
    return {
        "title": string(ld.get("title")) or parser.meta.get("og:title", "") or " ".join(parser.title.split()),
        "site": string(org.get("name") if isinstance(org, dict) else org) or parser.meta.get("og:site_name", ""),
        "location": "; ".join(dict.fromkeys(n for n in names if n)),
        "posted_at": string(ld.get("datePosted")),
        "description": html_to_text(unescape(ld["description"])) if isinstance(ld.get("description"), str) else "",
    }
