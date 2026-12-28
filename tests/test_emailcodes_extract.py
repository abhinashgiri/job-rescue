"""What counts as a code or a confirmation link, and who may send one."""

import time
from email import message_from_bytes

import pytest

from emailcodes_fake import mail
from jobrescue.apply import emailcodes as ec

SITES = {"acme.example", "greenhouse.io"}


def codes(raw, want="code"):
    m = message_from_bytes(raw)
    return [v for _, v in ec.extract(m, ec._decoded(m["Subject"]), SITES, want)]


@pytest.mark.parametrize("subject,text,expected", [
    ("Your code", "Your verification code is 482913.", "482913"),
    ("482913 is your Acme verification code", "Do not share it.", "482913"),
    ("Verify your email", "Enter this code to continue:\n\n482913\n\nIt expires in 10 minutes.", "482913"),
    ("Verify", "Your one-time passcode: 0042", "0042"),
    ("Acme careers", "Use 71350982 to verify your email address.", "71350982"),
    ("Acme careers", "OTP: 55123", "55123"),
    ("Acme careers", "Your PIN is 9075", "9075"),
    ("Acme careers", "Your security code is 482 913", "482913"),
    ("Acme careers", "Your security code is 482-913.", "482913"),
    ("Acme careers", "Verification code\n4 8 2 9 1 3", "482913"),
    ("Acme careers", "Your verification code is K7QX2M", "K7QX2M"),
    ("Security code for your application", "Copy and paste this code into the security code field on your application:\n\nfYdNzQeL\n\nThanks", "fYdNzQeL"),
    ("Acme careers", "Your access code: XK4-9PL", "XK4-9PL"),
    ("Acme careers", "Your code is BKXQTR", "BKXQTR"),
    ("Acme careers", "Use this code to continue your application: 482913", "482913"),
    # decoys next to a real code
    ("Order 99812", "Thanks for applying in 2026. Your code is 482913. Call +91 98765 43210 for help.\n© 2026 Acme, Bengaluru 560001", "482913"),
    ("Verify", "Hi Asha,\nJob 774411 at Acme. Verification code: 482913\nMountain View, CA 94043", "482913"),
    ("Verify", "Your code: 482913\nIf that fails open https://acme.example/verify?code=111222", "482913"),
    ("Verify", "Verification code 482913, valid for 3600 seconds. Fee: $5000 or INR 20000", "482913"),
    ("Verify", "Your code is 482913. It expires on 28/12/2026 (2026-12-28).\nRef: 88120045", "482913"),
    ("Verify", "Reference number 123456. Your verification code is: 654321", "654321"),
])
def test_finds_the_code(subject, text, expected):
    assert codes(mail("no-reply@acme.example", subject, text)) == [expected]


@pytest.mark.parametrize("subject,text", [
    ("Welcome", "Thanks for joining Acme in 2026."),
    ("Verify your email", "Click the link below. © 2026 Acme Inc, 1600 Main Street"),
    ("Your application", "Your application number is 123456."),
    ("Your application", "Job code: 778812. PIN code 560001. Use promo code SAVE2026 today."),
    ("Verify your email", "Questions? Call 1800-123-4567 or +1 (415) 555-0100."),
    ("Verify your email", "https://acme.example/verify/482913?code=482913"),
    ("Verify your email", "Please verify your account to continue. We are hiring 5000 people."),
    ("Offer", "The base pay is $120000 and the bonus is 15000 USD."),
    ("Verify your email", "Confirm your LinkedIn profile and VERIFY your account"),
])
def test_decoys_are_not_codes(subject, text):
    assert codes(mail("no-reply@acme.example", subject, text)) == []


def test_two_codes_are_reported_as_two():
    text = "Your old code is 111222.\nYour new code is 333444."
    assert codes(mail("no-reply@acme.example", "Verify", text)) == ["111222", "333444"]
    assert codes(mail("no-reply@acme.example", "Verify", "Code: 111222\nAgain, your code is 111222")) == ["111222"]


HTML = """<html><head><title>999111</title><style>.code{width:600000px}</style></head><body>
<table><tr><td>Hi&nbsp;Asha,</td></tr><tr><td><p>Your verification code is</p>
<div class="code"><b>48</b><b>29</b>&#49;3</div></td></tr>
<tr><td><img src="https://t.example/123456.gif">Acme, 12 MG Road, Bengaluru 560001</td></tr></table></body></html>"""


def test_html_only_mail_and_encodings():
    from email.mime.text import MIMEText

    for charset in ("utf-8", "iso-8859-1", "utf-16"):
        message = MIMEText(HTML, "html", charset)
        message["Subject"], message["From"] = "Acme", "a@acme.example"
        assert codes(message.as_bytes()) == ["482913"], charset
    quoted = (b"From: a@acme.example\nSubject: =?utf-8?B?QWNtZSBjw7NkaWdv?=\nContent-Type: text/plain; charset=nonsense\n"
              b"Content-Transfer-Encoding: quoted-printable\n\nYour verification c=\node is 482=\n913\n")
    assert codes(quoted) == ["482913"]


def test_both_alternatives_say_the_same_and_attachments_are_not_read():
    raw = mail("a@acme.example", "Acme", "Your code is 482913", "<p>Your code is <b>482913</b></p>", attach="Your code is 777888")
    assert codes(raw) == ["482913"]
    assert codes(mail("a@acme.example", "Acme", "Hello", attach="Your code is 777888")) == []


# --- senders ---------------------------------------------------------------------------


@pytest.mark.parametrize("sender,ok", [
    ("no-reply@acme.example", True),
    ("Acme Careers <jobs@mail.acme.example>", True),
    ("no-reply@us.greenhouse-mail.io", True),
    ("no-reply@greenhouse.io.evil.example", False),
    ("no-reply@greenhouse-io.example", False),
    ("no-reply@notacme.example", False),
    ('"no-reply@acme.example" <x@evil.example>', False),
    ("no-reply@acme.example <x@evil.example>", False),
    ("a@acme.example, b@evil.example", False),
    ("=?utf-8?q?=3Cno-reply=40acme=2Eexample=3E?= <x@evil.example>", False),
    ("no-reply@myworkday.com", False),  # another system than the one applied on
    ("no-reply@evil.example (no-reply@acme.example)", False),
    ("", False),
])
def test_sender_domain(sender, ok):
    head = message_from_bytes(f"From: {sender}\nSubject: x\n\n".encode())
    assert (ec.sender_domain(head) in ec.allowed_senders(SITES)) is ok


def test_two_from_headers_are_refused():
    head = message_from_bytes(b"From: a@acme.example\nFrom: b@acme.example\n\n")
    assert ec.sender_domain(head) == ""


def verified(*results, sender="a@acme.example"):
    lines = "".join(f"Authentication-Results: {r}\n" for r in results)
    head = message_from_bytes(f"{lines}From: {sender}\n\n".encode())
    return ec.sender_verified(head, ec.sender_domain(head))


@pytest.mark.parametrize("result", [
    "mx.example.com; dkim=pass header.d=acme.example",
    "mx.example.com; dkim=pass header.i=@acme.example header.s=x header.b=\"Ab/c+d=\"",
    "mx.example.com; dkim=pass header.i=@mail.acme.example header.d=acme.example",
    "mx.example.com; spf=pass smtp.mailfrom=acme.example",
    "mx.example.com; spf=pass (mx: domain of b@acme.example (ok) permits 192.0.2.1) smtp.mailfrom=\"prvs=1=b@bounce.acme.example\"",
    "mx.example.com; spf=pass smtp.mailfrom=prvs=12ab=b@acme.example",
    "mx.example.com; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=acme.example",
    "mx.example.com; dmarc=pass header.from=mail.acme.example",  # a subdomain is the same site
    "spf=none; dkim=none (not signed); dmarc=pass action=none header.from=acme.example;compauth=pass reason=100",  # no server name
    "mx.example.com 1 ;\n\tDKIM/1 =  Pass\n\t(2048-bit; ok \\) really) (x)  Header.D = \"ACME.example\" ;\n  spf=neutral",
    "mx.example.com; dkim=fail header.d=sender.example; dkim=pass header.d=acme.example",
    "mx.example.com; dkim=pass (was dkim=fail; header.d=acme.example) header.d=acme.example",
    "mx.example.com; spf=softfail smtp.mailfrom=acme.example; dkim=pass header.d=acme.example",
])
def test_a_pass_for_the_senders_own_domain_is_proof(result):
    assert verified(result)


@pytest.mark.parametrize("result", [
    "mx.example.com; none",
    "",
    "mx.example.com; dkim=pass header.d=mailer.example; spf=pass smtp.mailfrom=b@mailer.example",  # a mailing service's own
    "mx.example.com; dkim=pass header.d=mailer.example header.i=@acme.example",
    "mx.example.com; dkim=pass header.d=acme.example.evil.example",
    "mx.example.com; dkim=pass header.d=notacme.example",
    "mx.example.com; dkim=pass",
    "mx.example.com; dkim=pass header.from=acme.example",
    "mx.example.com; spf=pass smtp.helo=acme.example",
    "mx.example.com; spf=pass smtp.mailfrom=acme.example@evil.example",
    "mx.example.com; spf=softfail smtp.mailfrom=acme.example; dkim=neutral header.d=acme.example",
    "mx.example.com; dmarc=bestguesspass header.from=acme.example",
    "mx.example.com; x-dkim=pass header.d=acme.example",
    "mx.example.com; spf=none (dkim=pass header.d=acme.example; dmarc=pass header.from=acme.example)",
    # a failure for this domain outweighs a pass
    "mx.example.com;\n dkim=fail (bad signature) header.i=@acme.example header.s=x; spf=pass smtp.mailfrom=acme.example",
    "mx.example.com; dkim=pass header.d=acme.example; spf=fail (no (at all)) smtp.mailfrom=bounce@mail.acme.example",
    "mx.example.com; dkim=fail; spf=pass smtp.mailfrom=acme.example",
    "mx.example.com; dkim=pass header.d=acme.example; dmarc=fail (p=NONE) header.from=acme.example",
    # the sender's own envelope address, trying to add a result
    'mx.example.com; spf=pass smtp.mailfrom="x; dmarc=pass header.from=acme.example; y="@evil.example',
    'mx.example.com; spf=pass smtp.mailfrom="x\\"; dmarc=pass header.from=acme.example; y=\\""@evil.example',
    'mx.example.com; spf=pass (domain of "x); dmarc=pass header.from=acme.example; y=("@evil.example ok) smtp.mailfrom=evil.example',
    # malformed
    "mx.example.com; dkim=pass header.d=acme.example; spf=none (open",
    "mx.example.com; dkim=pass header.d=acme.example) x",
    'mx.example.com; dkim=pass header.d="acme.example',
    "mx.example.com; dkim=pass header.d=acme.example; " + "x" * 9000,
])
def test_anything_else_is_not(result):
    assert not verified(result)


def test_only_the_topmost_result_counts():
    good, other = "mx.example.com; dkim=pass header.d=acme.example", "mx.example.com; dkim=pass header.d=evil.example"
    assert not verified()
    assert verified(good, other) and not verified(other, good)
    assert verified(good, "mx.example.com; dkim=fail header.d=acme.example")


def test_a_sender_on_a_subdomain_is_the_same_site():
    assert verified("mx.example.com; spf=pass smtp.mailfrom=acme.example", sender="a@mail.acme.example")


def test_mail_systems_count_only_on_their_own_sites():
    assert ec.allowed_senders({"acme.example"}) == {"acme.example"}
    assert ec.allowed_senders({"myworkdayjobs.com"}) == {"myworkdayjobs.com", "myworkday.com", "workday.com"}
    assert set(ec.MAIL_SYSTEMS) <= set(ec.ATS_SITES)


# --- links ------------------------------------------------------------------------------


def links(html=None, text=None, subject="Verify your email"):
    return codes(mail("a@acme.example", subject, text or "Hello", html), "link")


GOOD = "https://careers.acme.example/verify?token=abc123def456"


def test_confirmation_links():
    assert links(f'<a href="{GOOD}">Verify email</a> <a href="https://acme.example/privacy">Privacy</a>') == [GOOD]
    assert links(f'<p>To confirm your address <a href="{GOOD.replace("verify", "u/9")}">click here</a></p>') == [GOOD.replace("verify", "u/9")]
    assert links(text=f"Please open this address: {GOOD}.") == [GOOD]
    assert links(f'<a href="{GOOD}">Verify</a><a href="{GOOD}">{GOOD}</a>', f"Verify: {GOOD}") == [GOOD]
    assert links('<a href="https://acme.example/a?x=1">Verify email</a><a href="https://acme.example/b?x=2">Confirm email</a>') == [
        "https://acme.example/a?x=1", "https://acme.example/b?x=2"]


@pytest.mark.parametrize("url", [
    "http://acme.example/verify?t=1",  # not encrypted
    "https://acme.example.evil.example/verify?t=1",
    "https://acme.example@evil.example/verify?t=1",
    "https://evil.example\\@acme.example/verify?t=1",
    "https://acme.example:8443/verify?t=1",
    "https://click.mailer.example/ls/verify?to=https://acme.example/verify",
    "https://аcme.example/verify?t=1",  # a Cyrillic letter
    "https://acme.example/",
    "javascript:alert(1)//acme.example/verify",
    "//acme.example/verify?t=1",
    "https://[bad/verify",
])
def test_other_addresses_are_never_used(url):
    assert links(f'<a href="{url}">Verify email</a>') == []


@pytest.mark.parametrize("label,path", [
    ("Unsubscribe", "/unsubscribe?verify=1"), ("Reset password", "/reset/confirm?t=1"), ("This wasn't me", "/verify/no?t=1"),
    ("Confirm your application", "/a?t=1"), ("Continue", "/submit-application/confirm?t=1"), ("Cancel", "/confirm-cancel?t=1"),
    ("See all jobs", "/jobs?t=1"),
])
def test_links_that_do_something_else(label, path):
    assert links(f'<a href="https://acme.example{path}">{label}</a>') == []


def test_a_mail_that_asks_to_confirm_the_application_is_left_to_the_user():
    assert links(f'<a href="{GOOD}">Confirm</a>', subject="Please confirm your application") == []


def test_hints_and_reprs_hold_no_code():
    assert ec._hint("482913 is your code, or 48-29") == "••• is your code, or •••"
    assert "482913" not in repr(ec.Verification("code", "482913", "acme.example", "x"))
    assert "pw-example" not in repr(ec.Credentials("h", 993, "u", "pw-example"))


@pytest.mark.parametrize("junk", ["a" * 200_000, "1 " * 100_000, "code " * 50_000, "<a href=x>" * 20_000, "(" * 200_000])
def test_odd_mails_do_not_hang(junk):
    began = time.monotonic()
    raw = mail("a@acme.example", "Hello", junk, junk, auth="x; " + "(" * 2000)
    codes(raw, None)
    assert not ec.sender_verified(message_from_bytes(raw), "acme.example")
    for text in ("x; dkim=pass" + " a=b" * 1900, "x; dkim=pass" + " " * 7900 + "!", "x; dkim=pass " + "a" * 7900):
        assert not verified(text)
    assert time.monotonic() - began < 5
