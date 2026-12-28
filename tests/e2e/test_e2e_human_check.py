"""The practice board's "I'm not a robot" box: only a person may tick it."""

CHECKED = "banyan-site-reliability-engineer"
BOX = "I'm not a robot"


def tick_as_a_person(rig):
    """Stands in for a real click. The board's script fills the hidden `human_token` from the
    widget's `data-token` only when the click is trusted (`event.isTrusted`), and nothing sent
    from a script, jsdom's own click() included, ever is. So this sets exactly the two things
    that script and the browser would have set after a person's click: the box is ticked, and
    `#human-token` holds the token. It runs as the person, never through the agent's tools."""
    rig.browser.user_script("""
      document.getElementById('human-checkbox').checked = true;
      document.getElementById('human-token').value = document.getElementById('human_check').dataset.token;
    """)


def never_touched(rig):
    return not [(op, label) for op, label in rig.browser.log if BOX in label or "human" in label.lower()]


def test_person_does_the_check(rig):
    rig.set_up(dry_run=False)
    requests = []

    def act(pending):
        requests.append(pending["prompt"])
        assert rig.browser.user_script("document.getElementById('human-checkbox').checked") is False
        tick_as_a_person(rig)

    app = rig.run(rig.apply(CHECKED), on_action=act, until=("ready_to_submit",))
    assert len(requests) == 1 and "human" in requests[0].lower()
    rig.call("POST", f"/api/applications/{app['id']}/submit")
    app = rig.run(app["id"])
    assert (app["status"], app["error"]) == ("submitted", "")
    assert [s["job_slug"] for s in rig.submissions()] == [CHECKED]
    assert "human_token" not in rig.submissions()[0]["fields"]
    assert never_touched(rig)


def test_skipped_check_is_reported_not_hidden(rig):
    rig.set_up(dry_run=False, apply_mode="auto")
    app = rig.run(rig.apply(CHECKED), on_action=lambda pending: None)  # says "done" without doing it
    assert app["status"] == "failed"
    assert "Tick the box to show you are human" in app["error"]
    assert rig.submissions() == [] and never_touched(rig)
    assert "submitted" not in [e["data"].get("status") for e in app["events"]]


def test_script_clicks_do_not_pass_the_check(rig):
    """The board's own guard, in the page: an untrusted click leaves the token empty."""
    rig.set_up(dry_run=False)
    seen = []

    def act(pending):
        rig.browser.user_script("document.getElementById('human-checkbox').click()")
        seen.append(rig.browser.user_script("document.getElementById('human-token').value"))

    app = rig.run(rig.apply(CHECKED, mode="auto"), on_action=act)
    assert app["status"] == "failed" and set(seen) == {""} and rig.submissions() == []
