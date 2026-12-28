"""snapshot.js against the practice board's real pages, inside jsdom (skipped without it).

Set JSDOM_DIR to a folder that has jsdom in it (the package itself, or a folder with
node_modules/jsdom) to run this.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jobrescue.apply import snapshot, tools
from jobrescue.apply.snapshot import PageSnapshot
from jobrescue.demo import forms
from jobrescue.demo.data import get_job
from jobrescue.demo.router import router


def _jsdom():
    for root in (os.environ.get("JSDOM_DIR"), "/tmp/fe-scratch"):
        for path in (Path(root), Path(root, "node_modules", "jsdom")) if root else ():
            if (path / "package.json").is_file() and json.loads((path / "package.json").read_text()).get("name") == "jsdom":
                return path
    return None


JSDOM, NODE = _jsdom(), shutil.which("node")
pytestmark = pytest.mark.skipif(not (JSDOM and NODE), reason="needs node and jsdom (set JSDOM_DIR)")

# jsdom has no layout: give every element that is not display:none a box, and body an innerText.
RUNNER = """
const fs = require('fs');
const [jsdom, script, page, url, values] = process.argv.slice(2);
const { JSDOM } = require(jsdom);
const { window } = new JSDOM(fs.readFileSync(page, 'utf8'), { url, runScripts: 'outside-only', pretendToBeVisual: true });
const shown = (el) => {
  for (let n = el; n; n = n.parentElement) if (window.getComputedStyle(n).display === 'none') return false;
  return true;
};
window.Element.prototype.getBoundingClientRect = function () {
  return shown(this) ? { x: 10, y: 10, left: 10, top: 10, right: 110, bottom: 30, width: 100, height: 20 }
    : { x: 0, y: 0, left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
};
Object.defineProperty(window.HTMLElement.prototype, 'innerText', { get() { return this.textContent; } });
for (const [id, value] of Object.entries(JSON.parse(values))) window.document.getElementById(id).value = value;
const result = window.eval(fs.readFileSync(script, 'utf8'))({ start: 1 });
process.stdout.write(JSON.stringify(result));
"""


@pytest.fixture
def look(tmp_path):
    """Snapshot of a practice-board page, after typing `values` (element id -> text)."""
    app = FastAPI()
    app.include_router(router, prefix="/demo")
    runner = tmp_path / "run.js"
    runner.write_text(RUNNER, "utf-8")
    with TestClient(app) as client:
        def run(path, **values):
            response = client.get(path)
            assert response.status_code == 200
            page = tmp_path / "page.html"
            page.write_text(response.text, "utf-8")
            done = subprocess.run(
                [NODE, str(runner), str(JSDOM), str(Path(snapshot.__file__).with_name("snapshot.js")), str(page),
                 f"http://127.0.0.1:8787{path}", json.dumps(values)],
                capture_output=True, text=True, timeout=60,
            )
            assert done.returncode == 0, done.stderr
            return PageSnapshot.model_validate_json(done.stdout), done.stdout
        yield run


KINDS = {"select": "select", "textarea": "textarea", "checkbox": "checkbox", "file": "file"}


def check_fields(page, fields):
    """Every field is listed once, with its label, kind and required mark."""
    for field in fields:
        if field.kind == "radio":
            found = [e for e in page.elements if e.kind == "radio" and e.group.startswith(field.label)]
            assert [e.label for e in found] == list(field.options), field.label
        else:
            mark = " *" if field.required else " (optional)"
            found = [e for e in page.elements if e.label == field.label + mark]
            assert len(found) == 1, (field.label, [e.label for e in page.elements])
            assert found[0].kind == KINDS.get(field.kind, "text"), field.label
        assert all(e.required == field.required for e in found), field.label


def the(page, **want):
    found = [e for e in page.elements if all(getattr(e, k) == v for k, v in want.items())]
    assert len(found) == 1, (want, [e.line() for e in found])
    return found[0]


def test_simple_form(look):
    page, _ = look("/demo/jobs/nimbus-backend-engineer/apply", first_name="Asha")
    fields = forms.simple_fields(get_job("nimbus-backend-engineer"))
    check_fields(page, fields)
    assert the(page, label="First name *").value == "Asha"
    resume = the(page, label="Resume *")
    assert resume.kind == "file" and ".pdf" in resume.accept
    boxes = [e for e in page.elements if e.kind == "checkbox"]
    assert [e.label for e in boxes if tools.is_consent_label(e.label)] == [f"{fields[-1].label} *"]
    submit = the(page, kind="button")
    assert submit.label == "Submit application" and submit.submits and tools.looks_like_final_submit(submit.label)
    assert not any(e.is_human_check for e in page.elements) and not page.human_text
    assert the(page, label="Are you legally authorized to work in India? *").options[1:] == list(fields[9].options)
    # Ordinary questions are not mistaken for consent.
    questions = [e for e in page.elements if e.kind in snapshot.FIELD_KINDS and e.kind != "checkbox"]
    assert [e.label for e in questions if tools.is_consent_label(e.label)] == []


def test_human_check_form(look):
    page, _ = look("/demo/jobs/banyan-site-reliability-engineer/apply")
    check_fields(page, forms.simple_fields(get_job("banyan-site-reliability-engineer")))
    checks = [e for e in page.elements if e.is_human_check]
    assert checks and any("not a robot" in e.label for e in checks)
    assert all("HUMAN CHECK" in e.line() and not e.passive for e in checks)
    assert not [e for e in page.elements if "robot" in e.label and not e.is_human_check]
    assert tools.looks_like_final_submit(the(page, kind="button").label)


def test_create_account_page(look):
    page, raw = look("/demo/jobs/kestrel-platform-engineer/create-account", password="hush-hush-1")
    check_fields(page, forms.CREATE_ACCOUNT_FIELDS)
    passwords = [e for e in page.elements if e.is_password]
    assert [e.label for e in passwords] == ["Password *", "Confirm password *"]
    assert [e.filled for e in passwords] == [True, False] and all(e.value == "" for e in passwords)
    assert "hush-hush-1" not in raw
    assert tools.is_consent_label(the(page, kind="checkbox").label)
    assert not tools.looks_like_final_submit(the(page, kind="button").label)


def test_sign_in_page(look):
    page, _ = look("/demo/jobs/kestrel-platform-engineer/signin")
    check_fields(page, forms.SIGN_IN_FIELDS)
    third = [e.label for e in page.elements if tools.is_third_party_sign_in(e.label)]
    assert third == ["Sign in with Google", "Apply with LinkedIn"]
