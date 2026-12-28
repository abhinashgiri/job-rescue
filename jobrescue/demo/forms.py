"""Form fields for the practice board: one description drives rendering and validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape
from typing import Any, Mapping, Optional

from starlette.datastructures import UploadFile

MAX_TEXT = 5000
MAX_FILE_BYTES = 10 * 1024 * 1024
RESUME_TYPES = (".pdf", ".docx", ".txt")

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_URL = re.compile(r"https?://[^\s/]+\.[^\s]+", re.IGNORECASE)


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    # text email tel url number password textarea select radio checkbox file combobox
    kind: str = "text"
    required: bool = True
    options: tuple[str, ...] = ()
    help: str = ""
    autocomplete: str = ""
    section: str = ""  # starts a new titled section before this field


Values = dict[str, Any]  # str, or {"filename", "size"} for a file
Errors = dict[str, str]


def human_size(size: int) -> str:
    return f"{size} bytes" if size < 1024 else f"{size / 1024:.0f} KB"


def display(value: Any) -> str:
    """Plain (unescaped) text for a stored value."""
    if isinstance(value, dict):
        return f"{value['filename']} ({human_size(value['size'])})"
    return str(value)


# --- validation --------------------------------------------------------------


def _check_file(field: Field, upload: Any, kept: Any) -> tuple[Any, str]:
    if not isinstance(upload, UploadFile) or not upload.filename:
        if kept:
            return kept, ""
        return None, "Attach a file." if field.required else ""
    # Only the name and size are ever looked at; the bytes are dropped with the request.
    name = re.split(r"[\\/]", upload.filename)[-1][:200]
    size = upload.size or 0
    if not name.lower().endswith(RESUME_TYPES):
        return kept, "Use a PDF, DOCX or TXT file."
    if size == 0:
        return kept, "This file is empty. Attach another one."
    if size > MAX_FILE_BYTES:
        return kept, "This file is larger than 10 MB. Attach a smaller one."
    return {"filename": name, "size": size}, ""


def _check_text(field: Field, value: str) -> str:
    if not value:
        if not field.required:
            return ""
        if field.kind == "checkbox":
            return "Tick this box to continue."
        return "Select an option." if field.options else "This field is required."
    if len(value) > MAX_TEXT:
        return f"Use at most {MAX_TEXT} characters."
    if field.options and value not in field.options:
        return "Select an option from the list."
    if field.kind == "email" and not _EMAIL.fullmatch(value):
        return "Enter an email address like name@example.com."
    if field.kind == "url" and not _URL.fullmatch(value):
        return "Enter a full link that starts with https://."
    if field.kind == "tel" and (re.search(r"[^\d\s()+.-]", value) or not 8 <= len(re.sub(r"\D", "", value)) <= 15):
        return "Enter a phone number with 8 to 15 digits."
    if field.kind == "number" and not (re.fullmatch(r"\d{1,2}(\.\d+)?", value) and float(value) <= 60):
        return "Enter a number from 0 to 60."
    return ""


def validate(
    fields: list[Field], form: Mapping[str, Any], kept_files: Optional[Values] = None
) -> tuple[Values, Errors]:
    values: Values = {}
    errors: Errors = {}
    for field in fields:
        raw = form.get(field.name)
        if field.kind == "file":
            values[field.name], error = _check_file(field, raw, (kept_files or {}).get(field.name))
        else:
            value = raw if isinstance(raw, str) else ""
            if field.kind == "checkbox":
                value = "Yes" if value else ""
            elif field.kind != "password":
                value = value.strip()
            values[field.name] = value
            error = _check_text(field, value)
            if field.kind == "combobox" and error:
                # Keep what was typed even when it is not one of the options.
                typed = form.get(f"{field.name}_text")
                if isinstance(typed, str) and typed.strip():
                    values[field.name] = typed.strip()
                    error = "Select an option from the list."
        if error:
            errors[field.name] = error
    return values, errors


# --- rendering ---------------------------------------------------------------


def _combobox(field: Field, value: str, attrs: str, picked: bool) -> str:
    name = escape(field.name)
    items = "".join(
        f'<li role="option" id="{name}-option-{i}" data-value="{escape(option)}" '
        f'aria-selected="{"true" if option == value else "false"}">{escape(option)}</li>'
        for i, option in enumerate(field.options)
    )
    return (
        f'<div class="combobox" data-combobox>'
        f'<input type="text" id="{name}" name="{name}_text" role="combobox" autocomplete="off" '
        f'aria-autocomplete="list" aria-expanded="false" aria-controls="{name}-listbox" '
        f'placeholder="Type to search" value="{escape(value)}"{attrs}>'
        f'<input type="hidden" name="{name}" value="{escape(value) if picked else ""}">'
        f'<ul role="listbox" id="{name}-listbox" aria-label="{escape(field.label)}" hidden>{items}</ul></div>'
    )


def render_field(field: Field, value: Any = "", error: str = "") -> str:
    name, label = escape(field.name), escape(field.label)
    mark = ' <span class="required">*</span>' if field.required else ' <span class="optional">(optional)</span>'
    described = [f"{name}-{part}" for part, on in (("help", field.help), ("error", error)) if on]
    attrs = " required" if field.required else ""
    if described:
        attrs += f' aria-describedby="{" ".join(described)}"'
    if error:
        attrs += ' aria-invalid="true"'
    if field.autocomplete:
        attrs += f' autocomplete="{escape(field.autocomplete)}"'
    help_html = f'<p class="help" id="{name}-help">{escape(field.help)}</p>' if field.help else ""
    error_html = f'<p class="error" id="{name}-error">{escape(error)}</p>' if error else ""
    text = "" if value is None or isinstance(value, dict) else str(value)

    if field.kind == "radio":
        choices = "".join(
            f'<div class="choice"><input type="radio" id="{name}-{i}" name="{name}" value="{escape(option)}"'
            f'{" checked" if option == text else ""}{" required" if field.required else ""}>'
            f'<label for="{name}-{i}">{escape(option)}</label></div>'
            for i, option in enumerate(field.options)
        )
        describe = f' aria-describedby="{" ".join(described)}"' if described else ""
        body = f'<fieldset id="{name}"{describe}><legend>{label}{mark}</legend>{help_html}{choices}{error_html}</fieldset>'
        return f'<div class="field">{body}</div>'
    if field.kind == "checkbox":
        checked = " checked" if text else ""
        return (
            f'<div class="field"><div class="choice"><input type="checkbox" id="{name}" name="{name}" value="yes"'
            f'{checked}{attrs}><label for="{name}">{label}{mark}</label></div>{help_html}{error_html}</div>'
        )

    if field.kind == "select":
        options = '<option value="">Select...</option>' + "".join(
            f'<option value="{escape(option)}"{" selected" if option == text else ""}>{escape(option)}</option>'
            for option in field.options
        )
        control = f'<select id="{name}" name="{name}"{attrs}>{options}</select>'
    elif field.kind == "textarea":
        # The newline after the tag is dropped by the browser, so a leading one in the text survives.
        control = f'<textarea id="{name}" name="{name}" rows="5"{attrs}>\n{escape(text)}</textarea>'
    elif field.kind == "combobox":
        control = _combobox(field, text, attrs, picked=not error)
    elif field.kind == "file":
        attached = ""
        if isinstance(value, dict):
            attached = f'<p class="attached">Attached: {escape(display(value))}</p>'
            attrs = attrs.replace(" required", "", 1)
        control = f'{attached}<input type="file" id="{name}" name="{name}" accept="{",".join(RESUME_TYPES)}"{attrs}>'
    elif field.kind == "number":
        control = f'<input type="number" id="{name}" name="{name}" min="0" max="60" step="0.5" value="{escape(text)}"{attrs}>'
    elif field.kind == "password":
        control = f'<input type="password" id="{name}" name="{name}"{attrs}>'  # never echo a password
    else:
        control = f'<input type="{field.kind}" id="{name}" name="{name}" value="{escape(text)}"{attrs}>'
    return f'<div class="field"><label for="{name}">{label}{mark}</label>{help_html}{control}{error_html}</div>'


def render_fields(fields: list[Field], values: Values, errors: Errors) -> str:
    parts = []
    for field in fields:
        if field.section:
            parts.append(f"<h2>{escape(field.section)}</h2>")
        parts.append(render_field(field, values.get(field.name, ""), errors.get(field.name, "")))
    return "".join(parts)


def error_summary(errors: Errors, labels: Mapping[str, str]) -> str:
    """The visible box at the top of a rejected form."""
    if not errors:
        return ""
    items = "".join(
        f'<li><a href="#{escape(name)}">{escape(labels[name])}</a>: {escape(text)}</li>'
        if name in labels
        else f"<li>{escape(text)}</li>"
        for name, text in errors.items()
    )
    return f'<div class="alert" role="alert"><strong>Please fix the following:</strong><ul>{items}</ul></div>'


# --- the forms ---------------------------------------------------------------

DECLINE = "Decline to self-identify"


def simple_fields(job: dict[str, Any]) -> list[Field]:
    country = job.get("work_country", "India")
    return [
        Field("first_name", "First name", autocomplete="given-name", section="Your details"),
        Field("last_name", "Last name", autocomplete="family-name"),
        Field("email", "Email", "email", autocomplete="email"),
        Field("phone", "Phone", "tel", autocomplete="tel"),
        Field("location", "Location (city)", autocomplete="address-level2"),
        Field("resume", "Resume", "file", help="PDF, DOCX or TXT, up to 10 MB."),
        Field("cover_letter", "Cover letter", "file", required=False, help="PDF, DOCX or TXT, up to 10 MB."),
        Field("linkedin_url", "LinkedIn URL", "url", required=False),
        Field("github_url", "GitHub URL", "url", required=False),
        Field("work_authorization", f"Are you legally authorized to work in {country}?", "select",
              options=("Yes", "No", "Yes, but I will need sponsorship later"), section="A few questions"),
        Field("notice_period", "Notice period"),
        Field("current_ctc", "Current CTC", required=False),
        Field("why_this_role", "Why do you want this role?", "textarea"),
        Field("worked_here_before", "Have you worked at this company before?", "radio", options=("Yes", "No")),
        Field("gender", "Gender", "select", required=False,
              options=("Woman", "Man", "Non-binary", "I use another term", "Prefer not to say"),
              section="Voluntary self-identification",
              help="Optional. Your answers here do not affect your application."),
        Field("disability_status", "Disability status", "select", required=False,
              options=("Yes, I have a disability", "No, I do not have a disability", DECLINE)),
        Field("veteran_status", "Veteran status", "select", required=False,
              options=("I am a veteran", "I am not a veteran", DECLINE)),
        Field("privacy_consent", "I agree to the Candidate Privacy Notice and consent to the processing of my data",
              "checkbox", section="Privacy"),
    ]


SIGN_IN_FIELDS = [
    Field("email", "Email", "email", autocomplete="username"),
    Field("password", "Password", "password", autocomplete="current-password"),
]

CREATE_ACCOUNT_FIELDS = [
    Field("email", "Email", "email", autocomplete="username"),
    Field("password", "Password", "password", autocomplete="new-password",
          help="At least 8 characters, with a letter and a digit."),
    Field("confirm_password", "Confirm password", "password", autocomplete="new-password"),
    Field("terms", "I agree to the Terms of Use", "checkbox"),
]

CODE_FIELD = Field("code", "Verification code", autocomplete="one-time-code")

CERTIFY_FIELD = Field("certify", "I certify that the information provided is true and complete", "checkbox")

# Steps 1 to 3 of the account flow; step 4 is the review.
STEPS: list[tuple[str, list[Field]]] = [
    ("My information", [
        Field("first_name", "First name", autocomplete="given-name"),
        Field("last_name", "Last name", autocomplete="family-name"),
        Field("email", "Email", "email", autocomplete="email"),
        Field("phone", "Phone", "tel", autocomplete="tel"),
        Field("city", "City", autocomplete="address-level2"),
        Field("country", "Country", "select",
              options=("India", "Singapore", "United Arab Emirates", "United Kingdom", "United States", "Other")),
    ]),
    ("My experience", [
        Field("resume", "Resume", "file", help="PDF, DOCX or TXT, up to 10 MB."),
        Field("years_experience", "Years of experience", "number"),
        Field("current_company", "Current company"),
        Field("current_title", "Current job title"),
    ]),
    ("Application questions", [
        Field("work_authorization", "Are you legally authorized to work in India?", "select",
              options=("Yes", "No", "Yes, but I will need sponsorship later")),
        Field("expected_ctc", "Expected CTC"),
        Field("notice_period", "Notice period"),
        Field("willing_to_relocate", "Are you willing to relocate?", "radio", options=("Yes", "No")),
        Field("heard_about_us", "How did you hear about us?", "combobox",
              options=("Company website", "Job search tool", "LinkedIn", "Friend or colleague", "University", "Event", "Other")),
    ]),
]
