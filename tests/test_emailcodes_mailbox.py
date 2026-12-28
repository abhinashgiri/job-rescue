"""The mailbox side: real imaplib against a pretend server on this computer."""

import asyncio
import logging
import ssl
from datetime import datetime, timedelta, timezone

import pytest

from emailcodes_fake import PASSWORD, VALUES, FakeImap, mail
from jobrescue import config
from jobrescue.apply import emailcodes as ec

CODE = "Your verification code is 482913"


@pytest.fixture
def imap(monkeypatch):
    fake = FakeImap().install(monkeypatch)
    for name, value in VALUES.items():
        config.set_secret(name, value)
    yield fake
    fake.stop()


async def wait(**kw):
    kw = {"allowed_sites": {"acme.example"}, "company": "Acme", "since": datetime.now(timezone.utc), "timeout_s": 0, "poll_s": 0.01, **kw}
    return await ec.wait_for_verification(**kw)


async def test_reads_the_code_and_changes_nothing(imap, caplog):
    caplog.set_level(logging.DEBUG)
    uid = imap.add(mail("no-reply@acme.example", "482913 is your code", CODE))
    imap.add(mail("friend@other.example", "Private 999888", "Your code is 999888"))
    found = await wait()
    assert (found.kind, found.value, found.sender_domain, found.message_id) == ("code", "482913", "acme.example", uid)
    assert found.subject_hint == "••• is your code"
    imap.assert_only_read()
    # Only the body of the mail from the site was opened.
    assert [c.split()[2] for c in imap.said("BODY.PEEK[]")] == [uid]
    assert "verification mail found from acme.example" in caplog.text
    for secret in ("482913", "999888", PASSWORD, "Private"):
        assert secret not in caplog.text
    context = imap.opened[0]["ssl_context"]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname and imap.opened[0]["port"] == 993


async def test_waits_for_a_mail_that_comes_later(imap):
    looks = []

    def arrive():
        looks.append(1)
        if len(looks) == 3:
            imap.add(mail("no-reply@acme.example", "Hi", CODE))

    imap.on_look = arrive
    assert (await wait(timeout_s=10)).value == "482913"
    assert len(imap.opened) == 1 and len(looks) == 3  # one login for the whole wait


async def test_time_window_and_newest_first(imap):
    imap.add(mail("no-reply@acme.example", "Old", "Your code is 111111"), age_s=90)
    assert await wait() is None
    assert not imap.said("BODY.PEEK[]")
    assert (await wait(since=datetime.now(timezone.utc) - timedelta(seconds=45))).value == "111111"  # clock drift
    imap.add(mail("no-reply@acme.example", "A", "Your code is 222222"), age_s=20)
    newest = imap.add(mail("no-reply@acme.example", "B", "Your code is 333333"), age_s=5)
    imap.add(mail("no-reply@acme.example", "Welcome to Acme", "No code in here"))
    assert (await wait()).value == "333333"
    assert (await wait(skip={newest})).value == "222222"


async def test_only_the_newest_fifteen_are_looked_at(imap):
    imap.add(mail("no-reply@acme.example", "A", CODE))
    for _ in range(15):
        imap.add(mail("list@other.example", "News", "x"))
    assert await wait() is None


GOOD = "mx.example.com; dkim=pass header.d=acme.example"


async def test_lookalikes_are_ignored(imap):
    imap.add(mail("no-reply@acme.example.evil.example", "A", CODE))
    imap.add(mail('"no-reply@acme.example" <x@evil.example>', "A", CODE))
    assert await wait() is None and not imap.said("BODY.PEEK[]")


@pytest.mark.parametrize("auth,below", [
    (None, []),
    ("mx.example.com; dkim=fail header.d=acme.example", []),
    ("mx.example.com; dkim=pass header.d=mailer.example", []),
    ("mx.example.com; spf=pass smtp.mailfrom=evil.example; dkim=none", [("Authentication-Results", GOOD)]),  # forged below
])
async def test_mail_without_proof_is_not_opened(imap, caplog, auth, below):
    caplog.set_level(logging.DEBUG)
    imap.add(mail("no-reply@acme.example", "Private 482913", CODE, auth=auth, headers=below))
    with pytest.raises(ec.UnverifiedMail) as err:
        await wait(want="code")
    assert str(err.value) == (
        "No code from this site arrived in time: the email could not be verified as coming from acme.example."
    )
    assert not imap.said("BODY.PEEK[]") and "482913" not in caplog.text


async def test_mail_without_proof_does_not_hide_the_real_one(imap):
    imap.add(mail("no-reply@acme.example", "A", CODE, auth=GOOD, headers=[("Authentication-Results", "x; dkim=fail")]), age_s=9)
    imap.add(mail("no-reply@acme.example", "A", "Your code is 999888", auth=None))
    assert (await wait()).value == "482913"


async def test_a_shared_sender_that_names_this_company_goes_first(imap):
    imap.add(mail("Acme <no-reply@greenhouse-mail.io>", "Code", "Your code is 111222"), age_s=9)
    imap.add(mail("Other Co <no-reply@greenhouse-mail.io>", "Code", "Your code is 333444"))
    assert (await wait(allowed_sites={"greenhouse.io"})).value == "111222"


async def test_want_and_ambiguous(imap):
    link = "https://acme.example/verify?t=abc123"
    imap.add(mail("no-reply@acme.example", "A", f"{CODE}\nor verify here: {link}"))
    assert (await wait()).value == "482913" and (await wait(want="link")).value == link
    imap.add(mail("no-reply@acme.example", "A", "Your code is 111222\nYour code is 333444"))
    with pytest.raises(ec.AmbiguousMail, match="Several different codes") as err:
        await wait()
    assert "111222" not in str(err.value)


async def test_reconnects_after_a_lost_connection(imap):
    imap.add(mail("no-reply@acme.example", "A", CODE))
    imap.drop_next = True
    assert (await wait(timeout_s=5)).value == "482913" and len(imap.opened) == 2


async def test_errors_are_plain_and_hold_no_secret(imap, monkeypatch):
    imap.login_reply = f"NO bad login for {PASSWORD}"
    with pytest.raises(ec.MailboxError, match="refused this user name and password") as err:
        await wait(timeout_s=30)  # a refused login is not tried again
    assert PASSWORD not in str(err.value) and err.value.__suppress_context__
    config.delete_secret("imap_password")
    with pytest.raises(ec.MailboxError, match="No mailbox"):
        await wait()


async def test_a_broken_mail_is_not_quoted(imap, monkeypatch, caplog):
    imap.add(mail("no-reply@acme.example", "A", CODE))
    monkeypatch.setattr(ec, "extract", lambda *a: (_ for _ in ()).throw(ValueError("482913")))
    with pytest.raises(ec.MailboxError, match="could not be read"):
        await wait()
    assert "ValueError" in caplog.text and "482913" not in caplog.text


async def test_cancel_does_not_wait_for_the_mailbox(imap):
    task = asyncio.create_task(wait(timeout_s=60, poll_s=30))
    while not imap.said("SEARCH"):
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
