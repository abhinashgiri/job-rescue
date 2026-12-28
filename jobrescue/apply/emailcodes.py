"""Reads the one email a site sends to confirm a new account, if the user switched that on.

Off by default. The user gives the app a mailbox (IMAP over TLS) in Settings. While an
application waits for a code or a confirmation link, this module looks at the newest
messages there and uses one only when the mailbox's own server vouches that the site being
applied to (or its job-board system) sent it.

Rules this module keeps (see "Email codes" in ARCHITECTURE.md):

- Read only: the mailbox is opened with EXAMINE and messages are fetched with BODY.PEEK, so
  nothing is ever marked, moved or deleted.
- The sender, subject and time of the newest messages are read; a body is fetched only when
  the sender qualifies. Attachments are skipped.
- No message text, code or link leaves through a log line, an exception or a subject hint.
  Errors raised here carry this module's own words, never the server's.
"""

from __future__ import annotations

import asyncio
import imaplib
import logging
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.message import Message
from email.utils import getaddresses
from html.parser import HTMLParser
from typing import Any, Callable, Iterable, Literal, Optional
from urllib.parse import urlsplit

from .. import config, db
from .sites import ATS_SITES, registrable

log = logging.getLogger(__name__)

SECRETS = ("imap_host", "imap_port", "imap_user", "imap_password")
DEFAULT_PORT = 993
TESTED_KEY = "email_access"  # kv: {"tested": bool}, true once these exact values logged in

TIMEOUT_S = 120.0
POLL_S = 6.0
NETWORK_TIMEOUT_S = 15
DRIFT = timedelta(seconds=60)  # mailbox clocks are never quite ours
MAX_MESSAGES = 15
MAX_TEXT = 30_000  # characters searched for a code
MAX_BODY_BYTES = 256_000  # the text comes first; this keeps big attachments from being downloaded

Kind = Literal["code", "link"]


@dataclass(frozen=True)
class MailSystem:
    """Where a job-board system sends mail from, and where its confirmation links lead."""

    senders: tuple[str, ...]
    links: tuple[str, ...]


# Registrable domains, by the names used in sites.ATS_SITES. A row counts only while the
# application is on one of that system's own sites. EVERY ENTRY IS FROM GENERAL KNOWLEDGE AND
# UNVERIFIED: none has been checked against a real message. A sender that is missing here only
# means that the user is asked, as they are without this feature; keep the table short.
MAIL_SYSTEMS: dict[str, MailSystem] = {
    # unverified: applicant mail comes from greenhouse.io or (us.)greenhouse-mail.io
    "greenhouse": MailSystem(("greenhouse.io", "greenhouse-mail.io"), ("greenhouse.io",)),
    # unverified: applicant mail comes from hire.lever.co
    "lever": MailSystem(("lever.co",), ("lever.co",)),
    # unverified: applicant mail comes from ashbyhq.com
    "ashby": MailSystem(("ashbyhq.com",), ("ashbyhq.com",)),
    # unverified: applicant mail comes from smartrecruiters.com
    "smartrecruiters": MailSystem(("smartrecruiters.com",), ("smartrecruiters.com",)),
    # unverified: applicant mail comes from workablemail.com, older mail from workable.com
    "workable": MailSystem(("workablemail.com", "workable.com"), ("workable.com",)),
    # unverified: applicant mail comes from recruitee.com
    "recruitee": MailSystem(("recruitee.com",), ("recruitee.com",)),
    # unverified: tenants send from <tenant>@myworkday.com, codes from (otp.)workday.com
    "workday": MailSystem(("myworkday.com", "workday.com"), ("myworkdayjobs.com", "myworkdaysite.com", "myworkday.com")),
    # unverified: applicant mail comes from eightfold.ai
    "eightfold": MailSystem(("eightfold.ai",), ("eightfold.ai",)),
    # unverified: Oracle Recruiting sends from ...mail.<region>.cloud.oracle.com
    "oracle": MailSystem(("oracle.com", "oraclecloud.com"), ("oraclecloud.com",)),
    # unverified: applicant mail comes from gem.com
    "gem": MailSystem(("gem.com",), ("gem.com",)),
}


@dataclass(frozen=True)
class Verification:
    kind: Kind
    value: str = field(repr=False)
    sender_domain: str
    subject_hint: str  # digits masked and cut short
    message_id: str = ""  # the message's IMAP UID, to pass back in `skip`


class MailboxError(Exception):
    """Why the mailbox could not help. The text is this app's own and safe to show."""


class AmbiguousMail(MailboxError):
    pass


class UnverifiedMail(MailboxError):
    """Mail came that names the site as its sender, but nothing proved that it is from there."""


# --- what the user saved ------------------------------------------------------------


@dataclass(frozen=True)
class Credentials:
    host: str
    port: int
    user: str
    password: str = field(repr=False)


def credentials() -> Optional[Credentials]:
    host, port, user, password = (config.get_secret(name) or "" for name in SECRETS)
    if not (host and user and password):
        return None
    return Credentials(host, int(port) if port.isdigit() else DEFAULT_PORT, user, password)


def tested() -> bool:
    return bool((db.kv_get(TESTED_KEY, {}) or {}).get("tested"))


def set_tested(value: bool) -> None:
    db.kv_set(TESTED_KEY, {"tested": value})


def enabled() -> bool:
    """Switched on by the user, with values that have passed the test."""
    return config.get_settings().email_codes_enabled and tested() and credentials() is not None


# --- the mailbox --------------------------------------------------------------------

_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_HEADERS = "BODY.PEEK[HEADER.FIELDS (FROM SUBJECT AUTHENTICATION-RESULTS)]"


@dataclass
class _Mail:
    uid: str
    received: datetime
    head: Message


def _login_problem(exc: Exception) -> str:
    """Our own words for a refused login. The server's may repeat the user name."""
    said = str(exc).lower()
    if "imap" in said and re.search(r"disabled|not enabled|turned off|not allowed", said):
        return "IMAP access is switched off for this account. Switch it on in the mail provider's settings."
    if re.search(r"application-specific|app(lication)? password", said):
        return "The mail provider wants an app password here, not the normal one."
    return "The mailbox refused this user name and password. Many providers need an app password."


class _Mailbox:
    """One read-only IMAP connection. Used from worker threads, one call at a time."""

    def __init__(self, creds: Credentials) -> None:
        self._creds = creds
        self._conn: Any = None
        self._lock = threading.Lock()

    def look(self, since: datetime, known: set[str]) -> list[_Mail]:
        """The newest messages received since then that are not in `known`; adds them to it."""
        with self._lock:
            self._open()
            day = since.astimezone(timezone.utc) - timedelta(days=1)  # SINCE goes by the server's calendar day
            found = self._run("uid", "SEARCH", None, "SINCE", f"{day.day}-{_MONTHS[day.month - 1]}-{day.year}")
            uids = sorted((int(u) for u in (found[0] or b"").split()), reverse=True)[:MAX_MESSAGES]
            new = [str(u) for u in uids if str(u) not in known]
            if not new:
                return []
            mails = [_read_head(meta, raw) for meta, raw in self._fetch(",".join(new), f"(UID INTERNALDATE {_HEADERS})")]
            known.update(new)
            return [m for m in mails if m is not None and m.uid in new and m.received >= since]

    def body(self, uid: str) -> Message:
        with self._lock:
            self._open()
            for _, raw in self._fetch(uid, f"(UID BODY.PEEK[]<0.{MAX_BODY_BYTES}>)"):
                return message_from_bytes(raw)
        return Message()

    def close(self) -> None:
        with self._lock:
            conn, self._conn = self._conn, None
            if conn is not None:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001 - it is over either way
                    pass

    def check(self) -> None:
        with self._lock:
            self._open()

    # --- below: the lock is held ---

    def _open(self) -> None:
        """Connect, or refresh the view of the inbox. Always EXAMINE, never SELECT."""
        creds = self._creds
        if self._conn is None:
            try:
                # imaplib's own default context does not check certificates; this one does.
                conn = imaplib.IMAP4_SSL(
                    creds.host, creds.port, ssl_context=ssl.create_default_context(), timeout=NETWORK_TIMEOUT_S
                )
            except socket.gaierror:
                raise ConnectionProblem(f"There is no server called {creds.host}.") from None
            except ssl.SSLError:
                raise ConnectionProblem(f"No secure connection to {creds.host} on port {creds.port} was possible.") from None
            except (OSError, imaplib.IMAP4.error):
                raise ConnectionProblem(f"{creds.host} did not answer on port {creds.port}.") from None
            try:
                conn.login(creds.user, creds.password)
            except Exception as exc:  # noqa: BLE001 - its text may repeat what was sent
                problem = _login_problem(exc)
                dropped = isinstance(exc, (OSError, imaplib.IMAP4.abort))
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    pass
                if dropped:
                    raise ConnectionProblem(f"{creds.host} closed the connection during the login.") from None
                raise MailboxError(problem) from None
            self._conn = conn
        self._run("select", "INBOX", readonly=True)

    def _run(self, method: str, *args: Any, **kwargs: Any) -> list[Any]:
        try:
            status, data = getattr(self._conn, method)(*args, **kwargs)
        except (OSError, imaplib.IMAP4.error):
            self._conn = None
            raise ConnectionProblem("The connection to the mailbox was lost.") from None
        if status != "OK":
            raise MailboxError("The mailbox did not let the app read the inbox.")
        return data

    def _fetch(self, uids: str, what: str) -> list[tuple[bytes, bytes]]:
        data = self._run("uid", "FETCH", uids, what)
        out = []
        for i, item in enumerate(data):
            if isinstance(item, tuple):
                after = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
                out.append((item[0] + b" " + after, item[1]))  # a server may put UID after the text
        return out


class ConnectionProblem(MailboxError):
    """Worth another try while there is time left."""


def _read_head(meta: bytes, raw: bytes) -> Optional[_Mail]:
    uid = re.search(rb"\bUID (\d+)", meta)
    local = imaplib.Internaldate2tuple(meta)
    if not uid or not local:
        return None
    received = datetime.fromtimestamp(time.mktime(local), timezone.utc)
    return _Mail(uid[1].decode(), received, message_from_bytes(raw))


def check_login(creds: Credentials) -> None:
    """Log in, open the inbox read-only, log out. Raises MailboxError with a plain reason."""
    mailbox = _Mailbox(creds)
    try:
        mailbox.check()
    finally:
        mailbox.close()


# --- who sent it --------------------------------------------------------------------


def _decoded(raw: str) -> str:
    try:
        return str(make_header(decode_header(raw)))
    except (HeaderParseError, LookupError, UnicodeError, ValueError):
        return raw


def sender_domain(head: Message) -> str:
    """The registrable domain of the one From address, "" when there is no single clear one.
    The display name counts for nothing: anybody can put an address in there."""
    lines = head.get_all("From", [])
    if len(lines) != 1:
        return ""
    # Parsed before any encoded word is decoded, so an encoded "<a@b>" cannot become an address.
    addresses = [a for _, a in getaddresses([str(lines[0]).replace("\r", "").replace("\n", " ")]) if a]
    if len(addresses) != 1 or addresses[0].count("@") != 1:
        return ""
    domain = addresses[0].rpartition("@")[2].lower()
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*", domain):
        return ""
    return registrable(domain)


MAX_AUTH = 8_000  # a longer header is not read at all: its end could hold a failure
_PROPERTY = r"\s+([a-z][\w.-]*)\s*=\s*(\S+)"
_RESULT = re.compile(rf"\s*(dkim|spf|dmarc)(?:\s*/\s*\d+)?\s*=\s*([a-z]+)((?:{_PROPERTY})*)\s*", re.I)
_PROPERTY_RE = re.compile(_PROPERTY, re.I)
_FAILED = re.compile(r"\s*(dkim|spf|dmarc)(?:\s*/\s*\d+)?\s*=\s*fail\b", re.I)
# What a pass must name, and what a failure may name.
_PROVES = {"dkim": ("header.d", "header.i"), "spf": ("smtp.mailfrom",), "dmarc": ("header.from",)}
_ABOUT = {"dkim": ("header.d", "header.i", "header.from"), "spf": ("smtp.mailfrom", "smtp.helo"), "dmarc": ("header.from",)}


def _auth_results(line: str) -> list[str]:
    """The header split at its semicolons, without comments; [] when it is malformed.

    The header repeats text the sender chose, such as the envelope address, whose quoted part
    may hold semicolons and brackets. So quoted text is kept as one word, and a comment with a
    quote in it (that address again, trying to close the comment early) spoils the whole header.
    """
    if len(line) > MAX_AUTH:
        return []
    out: list[str] = []
    depth, quoted, escaped = 0, False, False
    for ch in line:
        if escaped:
            escaped = False
            if quoted:
                out.append(ch if re.match(r"[\w.@-]", ch) else "_")
        elif ch == "\\" and (quoted or depth):
            escaped = True
        elif quoted:
            if ch == '"':
                quoted = False
            else:
                out.append(ch if re.match(r"[\w.@-]", ch) else "_")
        elif ch == '"':
            if depth:
                return []
            quoted = True
        elif ch == "(":
            depth += 1
            out.append(" ")
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return []
        elif not depth:
            out.append(ch)
    return [] if depth or quoted or escaped else "".join(out).split(";")


def _domain_in(value: str) -> str:
    domain = value.strip("<>").rpartition("@")[2].lower()
    return registrable(domain) if re.fullmatch(r"[a-z0-9_-]+(\.[a-z0-9_-]+)+", domain) else ""


def _named(properties: str, names: tuple[str, ...]) -> list[str]:
    return [_domain_in(value) for name, value in _PROPERTY_RE.findall(properties) if name.lower() in names]


def sender_verified(head: Message, domain: str) -> bool:
    """True when the mailbox's own server recorded that this mail really is from `domain`.

    Only the topmost Authentication-Results header counts: that server adds its own above
    everything the sender supplied, so any other may be forged. It must hold a dmarc, dkim or
    spf pass for this very domain (another domain's, such as a mailing service's, proves
    nothing) and no failure for it. A failure that names no domain counts as one for this domain.
    """
    lines = head.get_all("Authentication-Results", [])
    if not lines or not domain:
        return False
    proved = False
    for result in _auth_results(str(lines[0])):
        if failed := _FAILED.match(result):
            about = _named(result[failed.end():], _ABOUT[failed[1].lower()])
            if not about or domain in about:
                return False
        elif (m := _RESULT.fullmatch(result)) and m[2].lower() == "pass":
            about = _named(m[3], _PROVES[m[1].lower()])
            proved = proved or (bool(about) and set(about) == {domain})
    return proved


def _systems(allowed_sites: set[str]) -> list[MailSystem]:
    return [m for name, m in MAIL_SYSTEMS.items() if allowed_sites & {*ATS_SITES.get(name, ()), *m.links}]


def allowed_senders(allowed_sites: set[str]) -> set[str]:
    return {s for s in allowed_sites if s} | {d for m in _systems(allowed_sites) for d in m.senders}


def allowed_link_sites(allowed_sites: set[str]) -> set[str]:
    return {s for s in allowed_sites if s} | {d for m in _systems(allowed_sites) for d in m.links}


# --- the text of a message ------------------------------------------------------------


@dataclass
class _Anchor:
    url: str
    text: str
    around: str


_BLOCKS = {
    "address", "article", "blockquote", "br", "center", "div", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header",
    "hr", "li", "ol", "p", "pre", "section", "table", "tr", "ul",
}
_HIDDEN = {"head", "script", "style", "title", "template"}


class _Html(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[tuple[str, int, int]] = []  # href, and where its text starts and ends in `parts`
        self._href: Optional[tuple[str, int]] = None
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag in _HIDDEN:
            self._hidden += 1
        elif tag == "body":
            self._hidden = 0  # a <head> that was never closed
        elif tag == "a":
            self._end_link()
            self._href = (dict(attrs).get("href") or "", len(self.parts))
        elif tag in ("td", "th"):
            self.parts.append(" ")
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _HIDDEN:
            self._hidden = max(0, self._hidden - 1)
        elif tag == "a":
            self._end_link()
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(re.sub(r"\s+", " ", data))

    def _end_link(self) -> None:
        if self._href is not None:
            self.links.append((*self._href, len(self.parts)))
            self._href = None

    def close(self) -> None:
        super().close()
        self._end_link()


def _tidy(text: str) -> str:
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff\u00ad\u034f]", "", text)
    return re.sub(r" *\n[ \n]*", "\n", re.sub(r"[^\S\n]+", " ", text)).strip()


_URL = re.compile(r"\bhttps?://[^\s<>\"']+", re.I)


def _from_html(source: str) -> tuple[str, list[_Anchor]]:
    parser = _Html()
    parser.feed(source)
    parser.close()
    parts = parser.parts
    anchors = [
        _Anchor(
            href.strip(), _tidy("".join(parts[a:b])).replace("\n", " "),
            _tidy("".join(parts[max(0, a - 40):a]))[-140:] + " " + _tidy("".join(parts[b:b + 10]))[:60],
        )
        for href, a, b in parser.links
    ]
    return _tidy("".join(parts)), anchors


def _from_plain(source: str) -> tuple[str, list[_Anchor]]:
    text = _tidy(source)
    anchors = [
        _Anchor(m[0].rstrip(".,;:!?)]}"), "", f"{text[max(0, m.start() - 140):m.start()]} {text[m.end():m.end() + 60]}")
        for m in _URL.finditer(text)
    ]
    return text, anchors


def _parts(message: Message) -> Iterable[tuple[str, str]]:
    """(content type, text) of the readable parts. Attachments and forwarded mails are skipped."""
    kind = message.get_content_type()
    if message.get_content_maintype() == "message" or message.get_content_disposition() == "attachment" or message.get_filename():
        return
    if message.is_multipart():
        for part in message.get_payload():
            if isinstance(part, Message):
                yield from _parts(part)
    elif kind in ("text/plain", "text/html"):
        raw = message.get_payload(decode=True) or b""
        try:
            text = raw.decode(message.get_content_charset("utf-8"), "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
        yield kind, text


def _views(message: Message) -> list[tuple[str, list[_Anchor]]]:
    """The message as plain text and as HTML text; most mails carry both and say the same twice."""
    found: dict[str, list[str]] = {}
    for kind, text in _parts(message):
        found.setdefault(kind, []).append(text)
    views = []
    if plain := found.get("text/plain"):
        views.append(_from_plain("\n".join(plain)))
    if rich := found.get("text/html"):
        views.append(_from_html("\n".join(rich)))
    return views


# --- codes ----------------------------------------------------------------------------

_KEY = r"\b(?:verification|verify(?:ing)?|codes?|passcode|otp|one[- ]?time|pin|confirm(?:ation)?|authenticat(?:e|ion))\b"
_KEY_RE = re.compile(_KEY, re.I)
_OTHER_CODE = re.compile(
    r"\b(?:promo(?:tion(?:al)?)?|discount|coupon|voucher|referral|reference|job|req(?:uisition)?|area|country|dial(?:ling|ing)?"
    r"|error|status|zip|postal|post|pin|source|qr|gift|invit(?:e|ation)|company|tax|dress)[- ]?codes?\b", re.I
)
_NOISE = re.compile(
    r"https?://\S+|\bwww\.\S+|\S{1,80}@\S+"  # addresses
    r"|\+\d[\d ().-]{7,}\d|\(\d{2,5}\) ?\d{3,4}[ -]?\d{3,4}|\b\d{3,5}[ -]\d{3,4}[ -]\d{3,5}\b|\b\d{5} \d{5}\b"  # phone numbers
    r"|\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b", re.I  # dates
)
_CODE = re.compile(
    r"(?<![\w$€£₹¥#@./,+&-])(?:"
    r"(?P<spread>\d(?: \d){3,7})|(?P<pair>\d{3}[ -]\d{3})|(?P<digits>\d{4,8})"
    r"|(?P<mixed>[A-Za-z0-9]{6,8}|[A-Z0-9]{3,4}-[A-Z0-9]{3,4})"
    r")(?![\w%€£₹@]|[.,:/-]\w| \d)"
)
_NOT_BEFORE = re.compile(
    r"(?:\b(?:order|ticket|case|invoice|ref(?:erence)?|req(?:uisition)?|job|employee|tracking|phone|tel|fax|suite|floor|room|box|ext)"
    r"(?: (?:id|number|no\.?|num|code))?"
    r"|\b(?:application|request|account|candidate|member|customer|confirmation|id)(?: (?:id|number|no\.?|num)| ?#)"
    r"|\b(?:inr|usd|eur|gbp|rs\.?|©|copyright)|\b(?:call|text) (?:us )?(?:at|on))[^\w\n]*(?:is[^\w\n]*)?$", re.I
)
_NOT_AFTER = re.compile(
    r"^\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|employees|people|jobs|roles|users|customers"
    r"|companies|inr|usd|eur|gbp|street|st\.|road|rd\.|avenue|ave)\b", re.I
)
_US_ZIP = re.compile(r"\b[A-Z]{2} $")
_DIRECT = re.compile(r"^(?:[^.!?\d]{0,60}?(?:\bis|:|=|–|—|-))?\s*$", re.I | re.S)
_REVERSED = re.compile(rf"^\s*(?:is|as)\b[^.!?\n]{{0,60}}?{_KEY}", re.I)
_USE = re.compile(r"\b(?:use|enter|type|input)(?: the)?(?: code)?:?\s*$", re.I)
_USED_FOR = re.compile(rf"^[^.!?\n]{{0,60}}?{_KEY}", re.I)
_SENTENCE_END = re.compile(r"[.!?]\s|\n")
_WORDS = {"VERIFY", "CONFIRM", "ACTIVATE", "BUTTON", "ACCOUNT", "PLEASE", "SUBMIT", "PASSWORD", "EXPIRES", "EXPIRED", "INVALID"}


def _strength(text: str, start: int, end: int) -> int:
    """How clearly the text says that this token is the code: 3 it says so, 2 it stands alone
    near such words, 1 the same sentence speaks of a code, 0 nothing does."""
    before, after = text[max(0, start - 200):start], text[end:end + 120]
    keys = list(_KEY_RE.finditer(before))
    if keys and _DIRECT.match(before[keys[-1].end():]):
        return 3
    if _REVERSED.match(after) or (_USE.search(before) and _USED_FOR.match(after)):
        return 3
    alone = (not before or before.endswith("\n")) and (not after or after.startswith("\n"))
    if alone and (keys or _KEY_RE.search(after)):
        return 2
    near = before[-80:]
    if any(not _SENTENCE_END.search(near[k.end():]) for k in _KEY_RE.finditer(near)):
        return 1
    key = _KEY_RE.search(after[:60])
    return 1 if key and not _SENTENCE_END.search(after[: key.start()]) else 0


def find_codes(text: str) -> list[str]:
    """The code in a text; several when it does not say clearly which one."""
    text = _OTHER_CODE.sub("reference", _NOISE.sub(" ; ", text[:MAX_TEXT]))
    best: dict[tuple[int, bool], list[str]] = {}
    for m in _CODE.finditer(text):
        token = m[0]
        before = text[max(0, m.start() - 40):m.start()]
        if _NOT_BEFORE.search(before) or _NOT_AFTER.match(text[m.end():m.end() + 20]):
            continue
        strength = _strength(text, m.start(), m.end())
        if m["mixed"]:
            letters = re.sub(r"[\d-]", "", token)
            if letters == re.sub("-", "", token):  # no digit: a word, unless the mail says otherwise
                capitals = token.isupper() and token not in _WORDS
                if strength < 3 or not (capitals or re.search(r"[a-z][A-Z]", token)):
                    continue
            elif not letters:
                continue  # digits in an unusual shape, such as 1234-5678
        else:
            token = re.sub(r"\D", "", token)
            if len(token) == 4 and token[:2] in ("19", "20"):
                continue  # a year
            if len(token) == 5 and _US_ZIP.search(before):
                continue
        if strength:
            best.setdefault((strength, not m["mixed"]), []).append(token)
    return list(dict.fromkeys(best[max(best)])) if best else []


# --- links ------------------------------------------------------------------------------

_CONFIRMS = re.compile(r"verif(?:y|ies|ication)|confirm|activat|validat", re.I)
_OTHER_LINK = re.compile(
    r"unsubscrib|opt[-_ ]?out|preferences|reset|forgot|password|delete|deactivat|cancel|withdraw|report|decline|reject"
    r"|(?:was|is)(?:n['’]?t| not) (?:me|you)|not me\b|privacy|terms", re.I
)
# Confirming an account is one thing; an emailed link that sends the application is the user's.
_SENDS_APPLICATION = re.compile(
    r"\b(?:confirm|submit|complete|finali[sz]e|finish|send)[-_ /]?(?:(?:your|my|the|this)[-_ ])?(?:job[-_ ])?application\b", re.I
)
_VAGUE = re.compile(r"^(?:https?://.*|.*\b(?:click|here|link|button|continue|open|go|tap)\b.*|)$", re.I)


def link_site(url: str) -> str:
    """The registrable domain a link opens, "" for anything but a plain https address."""
    if not url.isascii() or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return ""  # browsers and urlsplit disagree about these
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme.lower() != "https" or parts.port not in (None, 443) or "@" in parts.netloc:
            return ""
    except ValueError:
        return ""
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
        return ""
    return registrable(host)


def find_links(anchors: list[_Anchor], sites: set[str], subject: str = "") -> list[str]:
    """The confirmation link among these; several when it is not clear which one."""
    if _SENDS_APPLICATION.search(subject):
        return []
    best: dict[int, list[str]] = {}
    for a in anchors:
        if link_site(a.url) not in sites:
            continue
        parts = urlsplit(a.url)
        path = f"{parts.path}?{parts.query}"
        if parts.path in ("", "/") and not parts.query:
            continue
        own = f"{a.text} {parts.path}"
        if _OTHER_LINK.search(own) or _SENDS_APPLICATION.search(own):
            continue
        if _CONFIRMS.search(a.text) and not a.text.lower().startswith("http"):
            strength = 3
        elif _CONFIRMS.search(path):
            strength = 2
        elif _VAGUE.match(a.text) and _CONFIRMS.search(a.around) and not _OTHER_LINK.search(a.around):
            strength = 1
        else:
            continue
        best.setdefault(strength, []).append(a.url)
    return list(dict.fromkeys(best[max(best)])) if best else []


# --- one message ---------------------------------------------------------------------------


def _hint(subject: str) -> str:
    # A code can stand in the subject, so anything that looks like one is masked.
    return re.sub(r"\S*\d\S*", "•••", " ".join(subject.split()))[:60]


def extract(message: Message, subject: str, sites: set[str], want: Optional[Kind] = None) -> list[tuple[Kind, str]]:
    """What a qualifying message offers. More than one entry means it is not clear which counts."""
    views = _views(message)
    if want != "link":
        for text in [subject, *(f"{subject}\n{text}" for text, _ in views)]:
            if codes := find_codes(text):
                return [("code", c) for c in codes]
    if want != "code":
        for _, anchors in reversed(views):  # HTML first: its links have names
            if links := find_links(anchors, sites, subject):
                return [("link", url) for url in links]
    return []


def _mentions(company: str, head: Message) -> bool:
    words = re.findall(r"\w{3,}", company.lower())
    text = _decoded(f"{head.get('From', '')} {head.get('Subject', '')}").lower()
    return bool(words) and words[0] in text


# --- waiting ---------------------------------------------------------------------------------


class _Watch:
    """Everything one wait remembers between looks. `look` runs in a worker thread."""

    def __init__(self, mailbox: _Mailbox, sites: set[str], company: str, since: datetime, want: Optional[Kind], skip: Iterable[str]) -> None:
        self.mailbox = mailbox
        self.since = since
        self.want = want
        self.company = company
        self.own = {s for s in sites if s}
        self.senders = allowed_senders(sites)
        self.link_sites = allowed_link_sites(sites)
        self.known = set(skip)
        self.unverified = ""  # the site a mail claimed to be from without proof
        self.waiting: list[_Mail] = []  # qualified, body not read yet (a lost connection can leave some)

    def look(self) -> Optional[Verification]:
        for mail in self.mailbox.look(self.since, self.known):
            domain = sender_domain(mail.head)
            if domain not in self.senders:
                continue
            if sender_verified(mail.head, domain):
                self.waiting.append(mail)
            else:
                self.unverified = domain
        # A job-board system mails for many employers: one that names this company goes first.
        self.waiting.sort(
            key=lambda m: (sender_domain(m.head) in self.own or _mentions(self.company, m.head), m.received, int(m.uid)), reverse=True
        )
        while self.waiting:
            mail = self.waiting[0]
            message = self.mailbox.body(mail.uid)
            self.waiting.pop(0)
            subject = _decoded(str(mail.head.get("Subject", "")))
            found = extract(message, subject, self.link_sites, self.want)
            if len(found) > 1:
                what = "codes" if found[0][0] == "code" else "links"
                raise AmbiguousMail(f"Several different {what} were found in the email.")
            if found:
                return Verification(found[0][0], found[0][1], sender_domain(mail.head), _hint(subject), mail.uid)
        return None


async def wait_for_verification(
    *,
    allowed_sites: set[str],
    company: str,
    since: datetime,
    timeout_s: float = TIMEOUT_S,
    poll_s: float = POLL_S,
    want: Optional[Kind] = None,
    skip: Iterable[str] = (),
) -> Optional[Verification]:
    """The code or link that one of `allowed_sites` mailed since then, or None when none came.

    `want` limits the search to codes or links; `skip` holds the message_id of mails already used.
    Raises MailboxError when the mailbox cannot be read, the mail is ambiguous, or the only mail
    from there could not be verified.
    """
    creds = credentials()
    if creds is None:
        raise MailboxError("No mailbox is set up.")
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    mailbox = _Mailbox(creds)
    watch = _Watch(mailbox, allowed_sites, company, since - DRIFT, want, skip)
    end = time.monotonic() + timeout_s
    problem: Optional[ConnectionProblem] = None
    try:
        while True:
            try:
                found = await asyncio.to_thread(watch.look)
                problem = None
            except ConnectionProblem as exc:
                found, problem = None, exc
            except MailboxError:
                raise
            except Exception as exc:  # noqa: BLE001 - its text or traceback could quote the mail
                log.warning("could not read the mailbox: %s", type(exc).__name__)
                raise MailboxError("The email could not be read.") from None
            if found is not None:
                log.info("verification mail found from %s", found.sender_domain)
                return found
            left = end - time.monotonic()
            if left <= 0:
                break
            await asyncio.sleep(min(poll_s, left))
    finally:
        # Not awaited: on a cancel the worker thread may still be busy, and the user should not wait for it.
        _in_background(mailbox.close)
    log.info("verification mail: none found")
    if problem is not None:
        raise problem
    if watch.unverified:
        raise UnverifiedMail(
            f"No {want or 'email'} from this site arrived in time: the email could not be verified as coming from {watch.unverified}."
        )
    return None


def _in_background(work: Callable[[], None]) -> None:
    asyncio.get_running_loop().run_in_executor(None, work)
