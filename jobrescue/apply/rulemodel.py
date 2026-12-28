"""A deterministic stand-in for Claude, for tests and the app's own system check.

THIS IS NOT A REPLACEMENT FOR CLAUDE. It cannot read a form it was not written for: it
matches labels against a short list of patterns, asks the user about everything else and
gives up early. It is good enough for the built-in practice board, and that is its whole
job: it lets the real tool loop, guards, manager and browser run end to end without an
API key, at no cost, with the same result every time. Never offer it as a way to apply to
a real job.

It implements `agent.ModelClient` and sees only what Claude would see: the first message
and the text of the tool results. Its label patterns are deliberately its own and not
imported from tools.py, so that a mistake in the app's guards shows up as a failed run
instead of being repeated on both sides.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from .. import config
from ..models import Profile

MAX_TURNS = 70
MAX_TRIES = 2  # per field, and per button on one page
MAX_SUBMITS = 2
MAX_ACTION_REQUESTS = 3  # human checks and codes, per run

# --- response objects, shaped like the SDK's -------------------------------------


@dataclass
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]
    type: str = "tool_use"


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass
class Reply:
    content: list[ToolUse]
    stop_reason: str = "tool_use"
    usage: Usage = field(default_factory=Usage)


Call = tuple[str, dict[str, Any]]

# --- reading the listing ----------------------------------------------------------

_LINE = re.compile(
    r'^(?P<ref>(?:f\d+-)?e\d+) (?P<kind>[\w-]+) "(?P<label>[^"]*)"'
    r'(?: placeholder="[^"]*")?(?P<flags>(?: \[[^\]]*\])*)(?: value="(?P<value>[^"]*)")?(?P<more>(?: \[[^\]]*\])*)'
    r"(?: accepts=.*?)?(?: options: (?P<options>.*?))?(?: INVALID: (?P<invalid>.*))?$"
)
_TEXT_KINDS = {"text", "textarea", "email", "tel", "url", "number", "search", "date", "month"}
_FIELDS = _TEXT_KINDS | {"select", "checkbox", "radio", "switch", "file", "combobox", "password"}


@dataclass
class Item:
    """One line of the page listing."""

    ref: str
    kind: str
    label: str
    group: str = ""
    value: str = ""
    required: bool = False
    disabled: bool = False
    on: bool = False  # ticked, or (password) filled
    human: bool = False
    options: list[str] = field(default_factory=list)
    invalid: str = ""


def _key(text: str) -> str:
    """A question without its required/optional mark, for comparing."""
    text = re.sub(r"\((optional|required)\)\s*$|[*✱]\s*$", "", text.strip(), flags=re.I)
    return " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())


def _parse_line(line: str, group: str) -> Optional[Item]:
    m = _LINE.match(line)
    if not m:
        return None
    flags = m["flags"] + m["more"]
    options = [o for o in (m["options"] or "").split(" | ") if o and not o.startswith("… (cut")]
    return Item(
        ref=m["ref"], kind=m["kind"], label=m["label"], group=group, value=m["value"] or "",
        required="[required]" in flags, disabled="[disabled]" in flags,
        on="[x]" in flags or "[filled]" in flags, human="[HUMAN CHECK" in flags,
        options=options, invalid=m["invalid"] or "",
    )


class Page:
    """The page as pieced together from full listings and change reports."""

    def __init__(self) -> None:
        self.url = ""
        self.title = ""
        self.text = ""
        self.errors: list[str] = []
        self.items: dict[str, Item] = {}

    def read(self, text: str) -> None:
        start = text.rfind("PAGE CHANGES (data from the website")
        if start < 0:
            start = text.rfind("PAGE (data from the website")
            if start < 0:
                return
            self.items, self.text = {}, ""
        self.errors = []
        section = group = ""
        for line in text[start:].splitlines()[1:]:
            if line.startswith("URL: "):
                self.url = line[5:]
            elif line.startswith("Title: "):
                self.title = line[7:]
            elif line.startswith("Headings: "):
                self.text += "\n" + line[10:]
            elif line in ("Messages and errors on the page:", "Visible text (start):", "New text:",
                          "Elements:", "Changed:", "New elements:"):
                section, group = line, ""
            elif line.startswith("  ! "):
                self.errors.append(line[4:])
            elif line.startswith("Gone: "):
                for ref in re.findall(r"(?:f\d+-)?e\d+", line):
                    self.items.pop(ref, None)
            elif section in ("Visible text (start):", "New text:"):
                self.text += "\n" + line
            elif line == "--":
                group = ""
            elif line.startswith("-- ") and line.endswith(" --"):
                group = line[3:-3]
            elif item := _parse_line(line, group):
                self.items[item.ref] = item

    @property
    def key(self) -> str:
        return self.url.split("#")[0].split("?")[0]


# --- label patterns ---------------------------------------------------------------

_PROFILE_FIELDS: list[tuple[str, str]] = [
    (r"(first|given) name", "first_name"),
    (r"(last|family) name|surname", "last_name"),
    (r"((your|full|legal|full legal) )?name", "full_name"),
    (r"(your |confirm |work |contact )?e ?mail( address)?", "email"),
    (r"(your |mobile |contact |cell )?(phone|mobile|telephone)( number)?|contact number", "phone"),
    (r"linkedin( (url|profile|profile url|link))?", "linkedin_url"),
    (r"github( (url|profile|profile url|link))?", "github_url"),
    (r"(portfolio|website|personal website|portfolio url|website url)", "portfolio_url"),
    (r"(current )?(city|town)|(current )?location( city)?", "city"),
    (r"state|province|state province", "state"),
    (r"country( of residence)?", "country"),
    (r"(postal|zip|pin)( code)?", "postal_code"),
    (r"(street )?address( line 1)?", "address_line"),
    (r"(current|present) (company|employer|organi[sz]ation)", "current_company"),
    (r"(current|present) (job )?(title|role|designation|position)", "current_title"),
    (r"(total )?years of (total |work |professional |relevant )?experience|total experience in years", "years_experience"),
    (r"notice period", "notice_period"),
    (r"current (ctc|salary|compensation)", "current_ctc"),
    (r"(expected|desired) (ctc|salary|compensation)|salary expectations?", "expected_ctc"),
    (r"(are you )?willing to relocate", "willing_to_relocate"),
    (r"gender", "gender"),
    (r"disability( status)?", "disability_status"),
    (r"veteran( status)?", "veteran_status"),
    (r"(race|ethnicity|race ethnicity|race or ethnicity)", "ethnicity"),
]
_SELF_ID = re.compile(r"\b(gender|disability|veteran|race|ethnicity)\b")
_CONSENT = re.compile(r"\b(agree|consent|certify|acknowledge|accept|attest|declare|confirm|terms|privacy)\b")
_CODE = re.compile(r"\b(verification|security|access|one time|confirmation)( pass)? ?code\b|\botp\b|\bpasscode\b")
_THIRD_PARTY = re.compile(r"\b(with|using|via) (google|linkedin|linked in|apple|microsoft|facebook|github|indeed)\b")
_OPEN = re.compile(r"^(apply|start (your |my )?application|i m interested)\b")
_FINAL = re.compile(r"\bsubmit\b|^(send|complete|finish)( (my|your|the))?( application)?$|^apply( now)?$")
_CREATE = re.compile(r"^(create( an| my| your)? account|register|sign up)\b")
_SIGN_IN = re.compile(r"^(sign in|log ?in|i already have an account|already have an account.*)$")
_NEXT = re.compile(r"^(save( and)? )?(continue|next|proceed)\b|^verify\b|^confirm( (code|email))?$")
_CLOSED = re.compile(
    r"no longer (accepting|available|open|active)|(position|role|job|posting|vacancy) (is|has been|has) (now )?(closed|filled|expired)", re.I
)
_RECEIVED = re.compile(
    r"application (received|submitted|sent|complete)|thank you for (applying|your application)"
    r"|(received|submitted) your application|successfully (applied|submitted)", re.I
)


def _yes(answer: str) -> bool:
    text = _key(answer)
    return bool(re.match(r"(yes|ok|okay|sure|agree|agreed|i agree|accept|i accept|i consent)\b", text)) and not re.search(
        r"\b(no|not|don|never|decline)\b", text
    )


# --- the model --------------------------------------------------------------------


class RuleModel:
    """`ModelClient` that decides by the rules above. One instance per application."""

    def __init__(self, profile: Profile) -> None:
        self.profile = profile
        self.page = Page()
        self._ids = itertools.count(1)
        self._read = 0
        self._turns = 0
        self._job_title = ""
        self._saved_lines: list[str] = []
        self._answers: dict[str, tuple[str, str]] = {}  # question key -> (answer, source)
        self._done: set[str] = set()  # refs dealt with; a redrawn page has new refs
        self._typed: set[str] = set()  # comboboxes typed into, whose option is still to be picked
        self._skipped: set[str] = set()  # question keys left alone
        self._tries: Counter[str] = Counter()
        self._clicks: Counter[tuple[str, str]] = Counter()
        self._calls: dict[str, Call] = {}
        self._trouble = ""  # the latest refusal, for the closing message
        self._filled = 0
        self._submits = 0  # times the app pressed the final button
        self._requests = 0  # times the user was sent to the browser
        self._mail_tries = 0
        self._mail_refused = False  # the app cannot read the emailed code, so the user has to
        self._asked_check: set[str] = set()  # human checks the user was already sent to
        self._account: Optional[bool] = None  # whether this site already has an account of ours
        self._sign_in_failed = False
        self._pushed = ""  # label of the button pressed last

    # --- ModelClient ---------------------------------------------------------------

    async def create(
        self, *, system: list[dict[str, Any]], tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Reply:
        for message in messages[self._read:]:
            if message["role"] == "user":
                for block in message["content"]:
                    self._absorb(block)
        self._read = len(messages)
        self._turns += 1
        calls = self._decide() if self._turns <= MAX_TURNS else [self._stuck("the form took too many steps")]
        content = []
        for call in calls:
            use = ToolUse(id=f"toolu_rule{next(self._ids):04d}", name=call[0], input=call[1])
            self._calls[use.id] = call
            content.append(use)
        return Reply(content=content)

    async def close(self) -> None:
        return None

    # --- reading -------------------------------------------------------------------

    def _absorb(self, block: dict[str, Any]) -> None:
        if block.get("type") == "text":
            if not self._turns:
                self._read_briefing(block["text"])
            return
        if block.get("type") != "tool_result":
            return
        content = block["content"]
        text = content if isinstance(content, str) else "\n".join(b.get("text", "") for b in content)
        name, args = self._calls.get(block["tool_use_id"], ("", {}))
        if block.get("is_error"):
            self._refused(name, args, text)
        else:
            self._worked(name, args, text)
        self.page.read(text)

    def _read_briefing(self, text: str) -> None:
        def section(tag: str) -> str:
            m = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", text, re.S)
            return m[1] if m else ""

        title = re.search(r"^Title: (.*)$", section("job"), re.M)
        self._job_title = title[1] if title else ""
        self._saved_lines = [line[2:] for line in section("saved_answers").splitlines() if line.startswith("- ")]
        self.page.read(section("page"))

    def _worked(self, name: str, args: dict[str, Any], text: str) -> None:
        self._trouble = ""
        if name == "ask_user":
            m = re.search(
                r"^(?:The user answered|Saved answer from the user): (.*?)(?=\nPAGE |\nNo visible change|\Z)", text, re.S | re.M
            )
            self._answers[_key(args["field_label"])] = ((m[1] if m else "").strip(), "user")
        elif name == "fill_secret" and self._account is None:  # the second field always reuses the first one's
            self._account = "newly generated: no" in text
        elif name == "ready_to_submit":
            self._submits += 1
        if name == "type_text":
            self._typed.add(args["ref"])
        elif name in ("fill", "select_option", "set_checked", "upload_file", "fill_secret", "fill_email_code"):
            self._filled += 1
            self._done.add(args["ref"])

    def _refused(self, name: str, args: dict[str, Any], text: str) -> None:
        if name == "fill_email_code":
            self._mail_refused = True
            return
        self._trouble = text.splitlines()[0]
        ref = args.get("ref", "")
        item = self.page.items.get(ref)
        if item is None or name in ("click", "ready_to_submit"):
            return
        question = self._question(item)
        if self._tries[self._step(name, question)] >= MAX_TRIES and not item.required:
            self._skipped.add(question)
        # A saved or given answer the form did not take: forget it, so the user is asked again.
        self._answers.pop(question, None)
        self._saved_lines = [line for line in self._saved_lines if not self._splits(line, question)]

    # --- deciding ------------------------------------------------------------------

    def _decide(self) -> list[Call]:
        page = self.page
        if self._submits and _RECEIVED.search(page.text + "\n" + page.title):
            return [("finish", {"outcome": "submitted", "summary": "The site confirmed that it received the application."})]
        fields = [i for i in page.items.values() if i.kind in _FIELDS and not i.human and not i.disabled]
        if not fields and _CLOSED.search(page.text):
            return [("finish", {"outcome": "blocked", "summary": "This posting is closed: the site is no longer accepting applications."})]
        if self._submits >= MAX_SUBMITS:
            return [self._stuck("the site did not accept the application")]
        if self._submits and not page.errors:  # pressing again could send it twice
            return [self._stuck("the site did not say whether it received the application")]
        if any(i.kind == "password" for i in fields):
            if call := self._account_page(fields):
                return [call]
        if call := self._code_page(fields):
            return [call]
        if calls := self._fill_in(fields):
            return calls
        if call := self._human_check():
            return [call]
        return [self._move_on(bool(fields))]

    def _stuck(self, what: str) -> Call:
        said = "; ".join(self.page.errors[:4]) or self._trouble
        return ("finish", {"outcome": "failed", "summary": f"Stopped because {what}." + (f" It said: {said}" if said else "")})

    # accounts

    def _account_page(self, fields: list[Item]) -> Optional[Call]:
        """Which way to go on a sign-in or registration page; None = fill in this one."""
        registering = sum(i.kind == "password" for i in fields) > 1
        errors = " ".join(self.page.errors)
        if registering:
            if re.search(r"already (exists|registered|have an account)", errors, re.I):
                if self._sign_in_failed:
                    return self._ask_to_sign_in()
                self._account = True
            if self._account and not self._sign_in_failed:
                return self._press(_SIGN_IN, "navigate")
            return None
        if self.page.errors and _SIGN_IN.match(self._pushed):
            self._sign_in_failed = True
        if self._sign_in_failed or not self._account:
            return self._press(_CREATE, "navigate")
        return None

    def _ask_to_sign_in(self) -> Call:
        if self._requests >= MAX_ACTION_REQUESTS:
            return self._stuck("nobody could sign in to the site")
        self._requests += 1
        return ("request_user_action", {
            "action": "Sign in to your account on this site.",
            "reason": "An account with your email exists there, but the stored password does not work.",
        })

    def _code_page(self, fields: list[Item]) -> Optional[Call]:
        code = next((i for i in fields if i.kind in _TEXT_KINDS and _CODE.search(_key(i.label))), None)
        if code is None or (code.value and not code.invalid):
            return None
        if not self._mail_refused and self._mail_tries < MAX_TRIES:
            self._mail_tries += 1
            return ("fill_email_code", {"ref": code.ref})
        if self._requests >= MAX_ACTION_REQUESTS:
            return self._stuck("the emailed code was not entered")
        self._requests += 1
        return ("request_user_action", {
            "action": f'Type the code the site sent you into "{code.label}" and continue.',
            "reason": "The site sent it by email or text message, and only you can read it.",
        })

    # fields

    @staticmethod
    def _question(item: Item) -> str:
        return _key(item.group if item.kind == "radio" and item.group else item.label)

    @staticmethod
    def _splits(line: str, question: str) -> str:
        """The answer in a "question: answer" line when it is about `question`."""
        for m in re.finditer(r": ", line):
            if _key(line[: m.start()]) == question:
                return re.sub(r" \(only for \S+\)$", "", line[m.end():])
        return ""

    def _profile_value(self, question: str) -> str:
        for pattern, name in _PROFILE_FIELDS:
            if re.fullmatch(pattern, question):
                value = getattr(self.profile, name)
                return "" if value is None else f"{value:g}" if isinstance(value, float) else str(value)
        return ""

    def _known(self, question: str) -> tuple[str, str]:
        """(answer, source), or ("", "") when only the user can tell."""
        if question in self._answers:
            return self._answers[question]
        for line in self._saved_lines:
            if answer := self._splits(line, question):
                return answer, "answer_bank"
        value = self._profile_value(question)
        return (value, "profile") if value else ("", "")

    def _fill_in(self, fields: list[Item]) -> list[Call]:
        """Everything that needs no question goes in one turn; the rest goes one by one."""
        together: list[Call] = []
        alone: list[Call] = []
        seen: set[str] = set()
        for item in fields:
            question = self._question(item)
            if item.ref in self._done or question in self._skipped or (item.kind == "radio" and question in seen):
                continue
            seen.add(question)
            call = self._field(item, question, fields)
            if call is None:
                continue
            if call[0] == "finish":
                return [call]
            simple = call[0] in ("fill", "select_option", "upload_file") or (call[0] == "set_checked" and item.kind == "radio")
            (together if simple else alone).append(call)
        calls = together or alone[:1]
        for name, args in calls:
            ref = args.get("ref")
            subject = self._question(self.page.items[ref]) if ref else _key(args.get("field_label", ""))
            step = self._step(name, subject)
            self._tries[step] += 1
            if self._tries[step] > MAX_TRIES:
                return [self._stuck(f'"{subject}" could not be filled in')]
        return calls

    def _step(self, name: str, question: str) -> str:
        """What a try is counted against: this kind of step for this question on this page."""
        kind = name if name in ("ask_user", "click") else "fill"
        return f"{self.page.key} {kind} {question}"

    def _field(self, item: Item, question: str, fields: list[Item]) -> Optional[Call]:
        """The next call for one field, or None when there is nothing to do for it."""
        ref = item.ref
        if item.kind == "password":
            return None if item.on else ("fill_secret", {"ref": ref, "name": "site_password"})
        if item.kind == "file":
            return self._file(item, question)
        if item.kind in ("checkbox", "switch"):
            return self._box(item, question)
        if item.kind == "radio":
            return self._radio(item, question, [i for i in fields if i.kind == "radio" and i.group == item.group])
        if item.kind == "combobox":
            return self._combobox(item, question)
        empty = not item.value or (item.kind == "select" and bool(re.match(r"(-|select|choose|please)", item.value, re.I)))
        if not empty and not item.invalid:
            wanted = self._profile_value(question)  # e.g. read wrongly from the resume by the site
            if item.kind == "select" or not wanted or wanted.casefold() == item.value.casefold():
                return None
            return ("fill", {"ref": ref, "text": wanted, "source": "profile"})
        answer, source = self._known(question)
        if item.invalid and not empty and answer.casefold() == item.value.casefold():
            return self._ask(item.label, f'The site did not accept "{item.value}" for "{item.label}" ({item.invalid}). What should it say?', item.options)
        if item.kind == "select":
            choices = [o for o in item.options if not re.match(r"(-|select|choose|please)", o, re.I)]
            option = next((o for o in choices if o.casefold() == answer.casefold()), "")
            if not option and answer and source != "profile":
                option = answer  # let the tool find it, or list the options
            if option:
                return ("select_option", {"ref": ref, "option": option, "source": source})
            return self._ask(item.label, item.label, choices) if item.required or _SELF_ID.search(question) else None
        if answer:
            return ("fill", {"ref": ref, "text": answer, "source": source})
        if item.kind == "textarea":
            if "cover letter" in question:
                return ("fill", {"ref": ref, "text": self.profile.cover_letter, "source": "profile"}) if self.profile.cover_letter else None
            return ("fill", {"ref": ref, "text": self._sentence(), "source": "generated"}) if item.required else None
        return self._ask(item.label, item.label) if item.required else None

    def _ask(self, label: str, question: str, options: Optional[list[str]] = None, sensitive: bool = False) -> Call:
        return ("ask_user", {
            "question": question, "options": options or [], "field_label": label, "sensitive": sensitive, "remember_hint": None,
        })

    def _file(self, item: Item, question: str) -> Optional[Call]:
        if item.value:
            return None
        letter = "cover letter" in f"{question} {_key(item.group)}"
        if letter:
            return ("upload_file", {"ref": item.ref, "kind": "cover_letter"}) if self.profile.cover_letter else None
        if item.required or re.search(r"\b(resume|cv)\b", f"{question} {_key(item.group)}"):
            return ("upload_file", {"ref": item.ref, "kind": "resume"})
        return None

    def _box(self, item: Item, question: str) -> Optional[Call]:
        if item.on or not item.required:
            return None  # optional boxes, marketing above all, stay as they are
        consent = bool(_CONSENT.search(question))
        answer, source = self._known(question)
        if not answer:
            text = f'The form asks you to agree to this: "{item.label}". Tick it?' if consent else item.label
            return self._ask(item.label, text, ["Yes, I agree" if consent else "Yes", "No"], sensitive=consent)
        if not _yes(answer):
            return ("finish", {"outcome": "blocked", "summary": f'The form cannot go on without "{item.label}", and you did not agree to it.'})
        return ("set_checked", {"ref": item.ref, "checked": True, "source": source})

    def _radio(self, item: Item, question: str, group: list[Item]) -> Optional[Call]:
        if any(i.on for i in group):
            return None
        answer, source = self._known(question)
        chosen = next((i for i in group if answer and i.label.casefold() == answer.casefold()), None)
        if chosen is not None:
            return ("set_checked", {"ref": chosen.ref, "checked": True, "source": source})
        if not any(i.required for i in group):
            return None
        return self._ask(item.group or item.label, item.group or item.label, [i.label for i in group])

    def _combobox(self, item: Item, question: str) -> Optional[Call]:
        options = [i for i in self.page.items.values() if i.kind == "option"]
        if item.value and not item.invalid and item.ref not in self._typed:
            return None
        answer, source = self._known(question)
        if not answer:
            if not item.required:
                return None
            if not options and self._tries[self._step("click", question)] < MAX_TRIES:
                return ("click", {"ref": item.ref, "intent": "other", "source": None})
            return self._ask(item.label, item.label, [i.label for i in options])
        if item.ref in self._typed:
            chosen = next((i for i in options if i.label.casefold() == answer.casefold()), None)
            if chosen is not None:
                self._done.add(item.ref)
                self._filled += 1
                return ("click", {"ref": chosen.ref, "intent": "choose_option", "source": source})
            self._typed.discard(item.ref)
            self._answers.pop(question, None)  # the list has nothing like it
            return self._ask(item.label, f'"{answer}" is not in the list for "{item.label}". Which one is right?', [i.label for i in options])
        return ("type_text", {"ref": item.ref, "text": answer, "source": source})

    def _sentence(self) -> str:
        p = self.profile
        years = f"{p.years_experience:g} years of experience" if p.years_experience else "experience"
        now = " at ".join(x for x in (p.current_title, p.current_company) if x)
        role = f"the {self._job_title} role" if self._job_title else "this role"
        return f"{f'I work as {now} and bring' if now else 'I bring'} {years}, and I would like to use that in {role}."

    # moving on

    def _human_check(self) -> Optional[Call]:
        checks = [i for i in self.page.items.values() if i.human]
        if not checks or any(i.on for i in checks) or self._requests >= MAX_ACTION_REQUESTS:
            return None
        # Ask once for each time the page is drawn; if the app or the site still complains, ask again.
        complaint = self._pushed == "final" and bool(self._trouble)
        if all(i.ref in self._asked_check for i in checks) and not complaint:
            return None
        self._trouble = ""
        self._asked_check.update(i.ref for i in checks)
        self._requests += 1
        return ("request_user_action", {
            "action": f'Complete the "{checks[0].label}" check on the page.',
            "reason": "The site wants to know that a person is present.",
        })

    def _press(self, pattern: re.Pattern[str], intent: str) -> Optional[Call]:
        for item in self.page.items.values():
            label = _key(item.label)
            if item.kind in ("button", "link") and not item.disabled and pattern.search(label) and not _THIRD_PARTY.search(label):
                self._clicks[(self.page.key, label)] += 1
                if self._clicks[(self.page.key, label)] > MAX_TRIES:
                    return self._stuck(f'"{item.label}" did not lead any further')
                self._pushed = label
                return ("click", {"ref": item.ref, "intent": intent, "source": None})
        return None

    def _move_on(self, has_fields: bool) -> Call:
        if not has_fields:
            return self._press(_OPEN, "open_form") or self._press(_NEXT, "next_step") or self._stuck("no application form was found on the page")
        buttons = [i for i in self.page.items.values() if i.kind == "button" and not i.disabled]
        final = next((i for i in buttons if _FINAL.search(_key(i.label)) and not _THIRD_PARTY.search(_key(i.label))), None)
        if final is not None:
            self._tries["final"] += 1
            if self._tries["final"] > MAX_SUBMITS * 3:
                return self._stuck("the application could not be handed over for submission")
            self._pushed = "final"
            return ("ready_to_submit", {
                "ref": final.ref,
                "summary": f"{self._filled} fields were filled in from your profile, your resume and your answers. "
                           "Please check them before sending.",
            })
        signing_in = sum(i.kind == "password" for i in self.page.items.values()) == 1
        for pattern in (_NEXT, _SIGN_IN, _CREATE) if signing_in else (_NEXT, _CREATE):
            if call := self._press(pattern, "next_step"):
                return call
        if self._filled:
            return ("finish", {
                "outcome": "filled_not_submitted", "summary": "The form is filled in, but no button to send it was found.",
            })
        return self._stuck("there was no way forward on the page")


def rule_model_factory() -> RuleModel:
    """`model_factory` for ApplyManager: a fresh RuleModel with the saved profile."""
    return RuleModel(config.get_profile())
