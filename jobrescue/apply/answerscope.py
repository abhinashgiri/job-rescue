"""Where a remembered answer may be used again.

"Have you worked here before?" has a different true answer at every employer, so an answer
to such a question is kept for that one company. When a question might be about the
employer it is treated as if it were: asking again costs a click, a wrong answer can cost
the job.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

COMPANY_PREFIX = "company:"
GLOBAL = "global"

_LEGAL_FORMS = {
    "inc", "incorporated", "llc", "llp", "ltd", "limited", "pvt", "private", "plc", "corp", "corporation", "co",
    "company", "gmbh", "ag", "bv", "sa", "sas", "ab", "oy", "pte", "pty",
}


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return re.sub(r"[^\w'+#]+", " ", text).split()


def normalise_company(name: str) -> str:
    """"Acme, Inc." and "ACME" are the same employer; "Acme Labs" is another one."""
    words = [w.strip("'") for w in _words(name)]
    while len(words) > 1 and words[-1] in _LEGAL_FORMS:
        words.pop()
    return " ".join(w for w in words if w)


def company_scope(name: str) -> str:
    """The answer-bank scope for one employer, "" when its name is unknown."""
    company = normalise_company(name)
    return COMPANY_PREFIX + company if company else ""


# About the person's history with, or reasons for, one employer, however it is put.
_EMPLOYER = re.compile(
    r"\bhear(d)? (about|of)\b|\b(find|found|learn(ed|t)?|discover(ed)?)( out)? (about )?(us|this (job|role|position|opening|opportunity|vacancy))\b"
    r"|\brefer(red|ral|rals|ree|rer|ring)\b"
    r"|\b(know|related to|relatives?|relations?|relationships?|family( members?)?|friends?|acquainted)\b.*"
    r"\b(work(s|ing)?|employ(ed|ees?)|anyone|someone|here|at|staff)\b"
    r"|\b(previous(ly)?|before|ever|former(ly)?|past|current(ly)?|already|last|prior)\b.*"
    r"\b(appl(y|ied|ication|ications)|interview(ed|s)?|employees?|contractor|intern(ed)?|(work(ed|ing)?|employ(ed|ment)) (here|at|by|for|with))\b"
    r"|\b(appl(y|ied)|interviewed|worked|employed|employees?)\b.*\b(previously|before|in the past)\b"
    r"|\bwhy (do|are|would|did|should|this|us|join|work|you)\b|\bmotivat(es|ed|ion|ions|ing)\b"
    r"|\b(interests?|interested|excites?|attracts?|attracted|appeals?|drew|draws)\b.*\b(you|in|about)\b"
    r"|\b(your|the) (source|recruiter)\b|^source$|\bconflicts? of interest\b"
)
# Words that can point at the employer or at this one job.
_MAYBE = re.compile(
    r"\b(us|we|our|ours|here|hiring (manager|team))\b"
    r"|\b(this|the|that) (company|organi[sz]ation|firm|employer|team|role|job|position|opening|opportunity|office|group|business)\b"
)


def is_about_employer(texts: Iterable[str], company: str = "", *, spoken: str = "") -> bool:
    """Whether any of `texts` (the form's label, the wording to save it under) asks about one
    employer or one job. `spoken` is Claude's own phrasing, which often names the company
    ("Acme asks for your notice period"), so there only the plain signs count."""
    name = normalise_company(company)
    for text in texts:
        plain = " ".join(_words(text))
        if _EMPLOYER.search(plain) or _MAYBE.search(plain) or (name and f" {name} " in f" {plain} "):
            return True
    return bool(_EMPLOYER.search(" ".join(_words(spoken))))
