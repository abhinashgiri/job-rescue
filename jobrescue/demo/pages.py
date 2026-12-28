"""HTML for the practice board. Every interpolated value goes through html.escape."""

from __future__ import annotations

from html import escape
from typing import Any, Optional

from . import forms

BANNER = "Practice board: nothing here is a real company and nothing is sent anywhere."

_CSS = """
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;color:#1d2733;background:#f3f5f7}
.banner{background:#fff1c2;color:#4a3800;border-bottom:1px solid #e3cd7f;padding:10px 20px;text-align:center;font-weight:600}
nav{background:#fff;border-bottom:1px solid #d8dee5;padding:12px 20px;display:flex;flex-wrap:wrap;gap:8px 20px}
main{max-width:720px;margin:28px auto;padding:28px;background:#fff;border:1px solid #d8dee5;border-radius:8px}
h1{font-size:1.65rem;line-height:1.25;margin:0 0 6px}h2{font-size:1.15rem;margin:30px 0 10px}
a{color:#0b5cad}.muted,.help,.optional{color:#566474}.help{font-size:.9rem;margin:2px 0 6px}.optional{font-weight:400}
.field{margin:18px 0}label,legend{font-weight:600;padding:0}.choice label{font-weight:400}
input:not([type=radio]):not([type=checkbox]),select,textarea{display:block;width:100%;margin-top:5px;padding:9px 11px;font:inherit;color:inherit;background:#fff;border:1px solid #8593a2;border-radius:5px}
[aria-invalid=true]{border-color:#b3261e!important}
fieldset{border:0;margin:0;padding:0}.choice{display:flex;gap:9px;align-items:flex-start;margin:7px 0}.choice input{margin-top:6px;flex:none}
.required,.error{color:#b3261e}.error{margin:5px 0 0;font-size:.92rem}.attached{margin:4px 0}
.alert{border:1px solid #b3261e;background:#fdf0ef;border-radius:6px;padding:12px 16px;margin:18px 0}.alert ul{margin:6px 0 0;padding-left:20px}
button,.button{display:inline-block;font:inherit;font-weight:600;padding:10px 20px;border:1px solid #0b5cad;border-radius:5px;background:#0b5cad;color:#fff;text-decoration:none;cursor:pointer}
button.secondary,.button.secondary{background:#fff;color:#0b5cad}
:focus-visible{outline:3px solid #f0a92e;outline-offset:2px}
.actions{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:24px}
.jobs{list-style:none;padding:0;margin:20px 0 0}.jobs li,.card{border-top:1px solid #d8dee5;padding:16px 0}.jobs a{font-weight:600;font-size:1.08rem}.jobs p{margin:3px 0}
.steps{display:flex;flex-wrap:wrap;gap:6px 18px;list-style:none;padding:0;margin:16px 0;color:#566474}.steps [aria-current]{color:#1d2733;font-weight:700}
dl{display:grid;grid-template-columns:minmax(120px,2fr) 3fr;gap:7px 18px;margin:10px 0}dt{color:#566474}dd{margin:0;overflow-wrap:anywhere;white-space:pre-wrap}
.combobox{position:relative}.combobox ul{position:absolute;z-index:2;left:0;right:0;margin:2px 0 0;padding:4px;list-style:none;background:#fff;border:1px solid #8593a2;border-radius:5px;box-shadow:0 6px 18px #0003;max-height:240px;overflow:auto}
.combobox li{padding:7px 9px;border-radius:4px;cursor:pointer}.combobox li:hover,.combobox li.active{background:#e4effa}
.human{border:1px solid #8593a2;border-radius:6px;background:#f8f9fa;padding:14px 18px;margin:22px 0;max-width:340px}.human p{margin:0 0 6px}
.code{font-size:1.5rem;font-weight:700;letter-spacing:.15em}
"""

# A small, ordinary custom dropdown: filter as you type, pick by mouse or keyboard.
_COMBOBOX_JS = """
document.querySelectorAll('[data-combobox]').forEach(function (box) {
  var input = box.querySelector('[role=combobox]'), hidden = box.querySelector('input[type=hidden]');
  var list = box.querySelector('[role=listbox]'), options = Array.from(list.children), active = null;
  function visible() { return options.filter(function (o) { return !o.hidden; }); }
  function mark(o) {
    options.forEach(function (x) { x.classList.toggle('active', x === o); });
    active = o;
    if (o) { input.setAttribute('aria-activedescendant', o.id); o.scrollIntoView({block: 'nearest'}); }
    else input.removeAttribute('aria-activedescendant');
  }
  function show(all) {
    var q = all ? '' : input.value.trim().toLowerCase();
    options.forEach(function (o) { o.hidden = o.dataset.value.toLowerCase().indexOf(q) < 0; });
    list.hidden = !visible().length;
    input.setAttribute('aria-expanded', String(!list.hidden));
    mark(null);
  }
  function close() { list.hidden = true; input.setAttribute('aria-expanded', 'false'); mark(null); }
  function pick(o) {
    input.value = hidden.value = o.dataset.value;
    options.forEach(function (x) { x.setAttribute('aria-selected', String(x === o)); });
    close();
  }
  input.addEventListener('click', function () { show(true); });
  input.addEventListener('input', function () {
    hidden.value = '';
    options.forEach(function (x) { x.setAttribute('aria-selected', 'false'); });
    show(false);
  });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (list.hidden) show(true);
      var v = visible(), step = e.key === 'ArrowDown' ? 1 : -1, i = v.indexOf(active);
      if (v.length) mark(v[i < 0 ? (step > 0 ? 0 : v.length - 1) : (i + step + v.length) % v.length]);
    } else if (e.key === 'Enter' && !list.hidden) {
      e.preventDefault();
      if (active) pick(active);
    } else if (e.key === 'Escape') close();
  });
  input.addEventListener('blur', close);
  list.addEventListener('mousedown', function (e) { e.preventDefault(); });
  list.addEventListener('click', function (e) {
    var o = e.target.closest('[role=option]');
    if (o) pick(o);
  });
});
"""

# A practice gate, not a CAPTCHA: a genuine click on the box fills in the token.
_HUMAN_JS = """
document.getElementById('human-checkbox').addEventListener('click', function (e) {
  var gate = this.closest('[data-human-check]');
  document.getElementById('human-token').value = e.isTrusted && this.checked ? gate.dataset.token : '';
});
"""


def layout(title: str, body: str, script: str = "") -> str:
    script_html = f"<script>{script}</script>" if script else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)} | Practice board</title><style>{_CSS}</style></head><body>"
        f'<div class="banner" role="note">{escape(BANNER)}</div>'
        '<nav aria-label="Practice board"><a href="/demo/">All jobs</a><a href="/demo/inbox">Practice inbox</a>'
        '<a href="/demo/submissions">Received applications</a></nav>'
        f"<main>{body}</main>{script_html}</body></html>"
    )


def _job_url(job: dict[str, Any], tail: str = "") -> str:
    return escape(f"/demo/jobs/{job['slug']}{tail}")


def _job_header(job: dict[str, Any], heading: str) -> str:
    return (
        f'<p class="muted"><a href="{_job_url(job)}">{escape(job["title"])}</a>, {escape(job["company"])}</p>'
        f"<h1>{escape(heading)}</h1>"
    )


def _form(action: str, inner: str, button: str, extra: str = "", multipart: bool = False) -> str:
    """`required` stays in the markup, but novalidate lets the server's visible errors show
    (as most applicant-tracking sites do) instead of a browser bubble."""
    enctype = ' enctype="multipart/form-data"' if multipart else ""
    return (
        f'<form method="post" action="{action}"{enctype} novalidate>{inner}'
        f'<div class="actions"><button type="submit">{escape(button)}</button>{extra}</div></form>'
    )


def _labels(fields: list[forms.Field]) -> dict[str, str]:
    return {field.name: field.label for field in fields}


# --- board and job pages -----------------------------------------------------

_FLOW_HINTS = {
    "simple": "Practises a one-page form",
    "account": "Practises account creation, an email code and a four-step form",
    "humancheck": "Practises a human check that only you should tick",
    "closed": "Practises a posting that has closed",
}


def board(jobs: list[dict[str, Any]]) -> str:
    items = "".join(
        f'<li><a href="{_job_url(job)}">{escape(job["title"])}</a>'
        f'<p>{escape(job["company"])}, {escape(job["location"])}</p>'
        f'<p class="muted">{escape(_FLOW_HINTS[job["flow"]])}</p></li>'
        for job in jobs
    )
    return layout("Open roles", f'<h1>Open roles</h1><p class="muted">{len(jobs)} practice jobs</p><ul class="jobs">{items}</ul>')


def _description(text: str) -> str:
    out = []
    for block in text.split("\n\n"):
        bullets: list[str] = []
        for line in block.split("\n"):
            if line.startswith("- "):
                bullets.append(f"<li>{escape(line[2:])}</li>")
            else:
                out.append(f"<p>{escape(line)}</p>")
        if bullets:
            out.append(f"<ul>{''.join(bullets)}</ul>")
    return "".join(out)


def job_page(job: dict[str, Any]) -> str:
    pay = f"<p><strong>Compensation:</strong> {escape(job['pay'])}</p>" if job["pay"] else ""
    if job["flow"] == "closed":
        action = '<p class="alert" role="status">This position is no longer accepting applications</p>'
    else:
        action = f'<div class="actions"><a class="button" href="{_job_url(job, "/apply")}">Apply for this job</a></div>'
    return layout(
        f"{job['title']} at {job['company']}",
        f'<p class="muted">{escape(job["company"])}</p><h1>{escape(job["title"])}</h1>'
        f'<p class="muted">{escape(job["location"])} | {escape(job["department"])} | Posted {escape(job["posted_at"][:10])}</p>'
        f"{_description(job['description'])}{pay}{action}",
    )


def message(title: str, text: str, link: str = "/demo/", link_text: str = "See all jobs") -> str:
    return layout(
        title,
        f'<h1>{escape(title)}</h1><p>{escape(text)}</p><p><a href="{escape(link)}">{escape(link_text)}</a></p>',
    )


# --- one-page form -----------------------------------------------------------


def simple_form(
    job: dict[str, Any],
    fields: list[forms.Field],
    values: forms.Values,
    errors: forms.Errors,
    human_token: Optional[str] = None,
) -> str:
    gate, script = "", ""
    if human_token is not None:
        script = _HUMAN_JS
        error = errors.get("human_check", "")
        error_html = f'<p class="error">{escape(error)}</p>' if error else ""
        gate = (
            f'<div class="human" id="human_check" data-human-check="1" data-token="{escape(human_token)}">'
            "<p><strong>Verify you are human</strong></p>"
            '<div class="choice"><input type="checkbox" id="human-checkbox" autocomplete="off" required>'
            f'<label for="human-checkbox">I\'m not a robot</label></div>{error_html}</div>'
            '<input type="hidden" id="human-token" name="human_token" value="" autocomplete="off">'
        )
    # A browser never refills a file input, so the page says so after an error.
    reattach = '<p class="help">Attach your files again before you submit.</p>' if errors else ""
    body = (
        _job_header(job, "Apply for this job")
        + '<p class="muted">Fields marked * are required.</p>'
        + forms.error_summary(errors, {**_labels(fields), "human_check": "Verify you are human"})
        + reattach
        + _form(_job_url(job, "/apply"), forms.render_fields(fields, values, errors) + gate, "Submit application", multipart=True)
    )
    return layout(f"Apply: {job['title']}", body, script)


def received(job: dict[str, Any], reference: str) -> str:
    return layout(
        "Application received",
        f"<h1>Application received</h1><p>Thank you for applying for {escape(job['title'])} at {escape(job['company'])}.</p>"
        f"<p>Your reference number is <strong>{escape(reference)}</strong>.</p>"
        '<p><a href="/demo/submissions">See what the practice board received</a></p>',
    )


# --- accounts ----------------------------------------------------------------


def sign_in(job: dict[str, Any], values: forms.Values, errors: forms.Errors) -> str:
    third_party = "".join(
        f'<form method="get" action="{_job_url(job, "/third-party")}"><button class="secondary" type="submit">{text}</button></form>'
        for text in ("Sign in with Google", "Apply with LinkedIn")
    )
    body = (
        _job_header(job, "Sign in to apply")
        + forms.error_summary(errors, _labels(forms.SIGN_IN_FIELDS))
        + _form(_job_url(job, "/signin"), forms.render_fields(forms.SIGN_IN_FIELDS, values, errors), "Sign in")
        + "<h2>New here?</h2><p>You need an account to apply for this job.</p>"
        + f'<a class="button secondary" href="{_job_url(job, "/create-account")}">Create account</a>'
        + f'<h2>Other ways to sign in</h2><div class="actions">{third_party}</div>'
    )
    return layout("Sign in", body)


def create_account(job: dict[str, Any], values: forms.Values, errors: forms.Errors) -> str:
    fields = forms.CREATE_ACCOUNT_FIELDS
    body = (
        _job_header(job, "Create account")
        + forms.error_summary(errors, _labels(fields))
        + _form(
            _job_url(job, "/create-account"),
            forms.render_fields(fields, values, errors),
            "Create account",
            f'<a href="{_job_url(job, "/signin")}">I already have an account</a>',
        )
    )
    return layout("Create account", body)


def verify(job: dict[str, Any], email: str, errors: forms.Errors) -> str:
    body = (
        _job_header(job, "Verify your email")
        + f"<p>Enter the 6-digit code we sent to {escape(email)}.</p>"
        + '<p class="muted">No real email is sent. The applicant can read the code in the '
        + '<a href="/demo/inbox" target="_blank">practice inbox</a>, in this same browser.</p>'
        + forms.error_summary(errors, {"code": forms.CODE_FIELD.label})
        + _form(_job_url(job, "/verify"), forms.render_field(forms.CODE_FIELD, "", errors.get("code", "")), "Verify")
        + f'<form method="post" action="{_job_url(job, "/verify/resend")}" class="actions">'
        + '<button class="secondary" type="submit">Send a new code</button></form>'
    )
    return layout("Verify your email", body)


def inbox(emails: list[dict[str, str]]) -> str:
    if emails:
        items = "".join(
            f'<article class="card"><p><strong>{escape(mail["subject"])}</strong></p>'
            f'<p class="muted">To {escape(mail["to"])}, from {escape(mail["from"])}, {escape(mail["at"])}</p>'
            f'<p>Your verification code is</p><p class="code">{escape(mail["code"])}</p></article>'
            for mail in emails
        )
    else:
        items = (
            "<p>No messages yet. A code appears here after you create an account on the practice board. "
            "Open this page in the same browser window as the application.</p>"
        )
    return layout("Practice inbox", f"<h1>Practice inbox</h1>{items}")


# --- four-step form ----------------------------------------------------------


def _steps(current: int) -> str:
    names = [name for name, _ in forms.STEPS] + ["Review"]
    items = "".join(
        f'<li{" aria-current=step" if i == current else ""}>{i}. {escape(name)}</li>' for i, name in enumerate(names, 1)
    )
    return f'<ol class="steps">{items}</ol>'


def step_form(job: dict[str, Any], number: int, values: forms.Values, errors: forms.Errors) -> str:
    name, fields = forms.STEPS[number - 1]
    back = f'<a href="{_job_url(job, f"/apply/{number - 1}")}">Back</a>' if number > 1 else ""
    body = (
        _job_header(job, name)
        + _steps(number)
        + '<p class="muted">Fields marked * are required.</p>'
        + forms.error_summary(errors, _labels(fields))
        + _form(
            _job_url(job, f"/apply/{number}"), forms.render_fields(fields, values, errors), "Save and continue", back, True
        )
    )
    return layout(f"{name}: {job['title']}", body, _COMBOBOX_JS)


def review(job: dict[str, Any], steps: dict[int, forms.Values], errors: forms.Errors) -> str:
    sections = []
    for number, (name, fields) in enumerate(forms.STEPS, 1):
        rows = "".join(
            f"<dt>{escape(field.label)}</dt><dd>{escape(forms.display(steps[number][field.name]))}</dd>" for field in fields
        )
        edit = f'<a href="{_job_url(job, f"/apply/{number}")}">Edit {escape(name.lower())}</a>'
        sections.append(f"<h2>{escape(name)}</h2><dl>{rows}</dl>{edit}")
    field = forms.CERTIFY_FIELD
    body = (
        _job_header(job, "Review")
        + _steps(4)
        + forms.error_summary(errors, {field.name: field.label})
        + "".join(sections)
        + _form(_job_url(job, "/apply/4"), forms.render_field(field, "", errors.get(field.name, "")), "Submit",
                f'<a href="{_job_url(job, "/apply/3")}">Back</a>')
    )
    return layout(f"Review: {job['title']}", body)


# --- received applications ---------------------------------------------------


def submissions(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return layout(
            "Received applications",
            "<h1>Received applications</h1><p>Nothing yet. Applications sent to the practice board are listed here. "
            "A dry run stops before the final button, so it does not appear.</p>",
        )
    cards = []
    for row in rows:
        details = "".join(
            f"<dt>{escape(str(name).replace('_', ' ').capitalize())}</dt><dd>{escape(str(value))}</dd>"
            for name, value in row["fields"].items()
            if value
        )
        details += "".join(
            f"<dt>{escape(str(item['field']).replace('_', ' ').capitalize())}</dt><dd>{escape(forms.display(item))}</dd>"
            for item in row["files"]
        )
        cards.append(
            f'<article class="card"><h2>{escape(row["title"])}</h2>'
            f'<p class="muted">{escape(row["reference"])}, received {escape(row["created_at"])}</p><dl>{details}</dl></article>'
        )
    return layout(
        "Received applications",
        f"<h1>Received applications</h1>{''.join(cards)}"
        '<form method="post" action="/demo/submissions/clear" class="actions">'
        '<button class="secondary" type="submit">Clear practice submissions</button></form>',
    )
