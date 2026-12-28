"""A pretend mail server for tests. It speaks just enough IMAP on 127.0.0.1 for the real imaplib,
and `install` makes `imaplib.IMAP4_SSL` connect to it (without TLS; the arguments are recorded).

`commands` holds every line the client sent, so a test can prove that nothing was changed."""

import imaplib
import re
import socketserver
import threading
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parseaddr

USER, PASSWORD = "asha.rao@example.com", "example-mail-password"
VALUES = {"imap_host": "imap.example.com", "imap_user": USER, "imap_password": PASSWORD}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def mail(sender, subject="Verify your email", text=None, html=None, headers=(), attach=None, auth="pass"):
    """`auth` is the Authentication-Results header the receiving server puts on top: "pass" for one
    that vouches for the sender's domain, None for no header. Ones in `headers` go below it."""
    message = EmailMessage()
    if auth == "pass":
        domain = parseaddr(sender)[1].rpartition("@")[2]
        auth = f"mx.example.com; spf=pass (ok) smtp.mailfrom=bounce@{domain}; dmarc=pass (p=NONE) header.from={domain}"
    if auth is not None:
        message["Authentication-Results"] = auth
    message["From"], message["To"], message["Subject"] = sender, USER, subject
    for name, value in headers:
        message[name] = value
    message.set_content(text if text is not None else "Please view this in HTML.")
    if html is not None:
        message.add_alternative(html, subtype="html")
    if attach is not None:
        message.add_attachment(attach.encode(), maintype="text", subtype="plain", filename="notes.txt")
    return message.as_bytes()


class FakeImap:
    def __init__(self):
        self.inbox = []  # (uid, received, bytes)
        self.commands = []
        self.opened = []  # keyword arguments of every IMAP4_SSL call
        self.login_reply = ""  # e.g. "NO [AUTHENTICATIONFAILED] Invalid credentials"
        self.on_look = None  # called at each SEARCH
        self.drop_next = False
        fake = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                fake._talk(self.rfile, self.wfile)

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def install(self, monkeypatch):
        address = self._server.server_address

        def connect(host, port, *, ssl_context, timeout):
            self.opened.append({"host": host, "port": port, "ssl_context": ssl_context, "timeout": timeout})
            return imaplib.IMAP4(*address, timeout=timeout)

        monkeypatch.setattr(imaplib, "IMAP4_SSL", connect)
        return self

    def stop(self):
        self._server.shutdown()
        self._server.server_close()

    def add(self, raw, age_s=0.0):
        uid = 100 + len(self.inbox)
        self.inbox.append((uid, datetime.now(timezone.utc) - timedelta(seconds=age_s), raw))
        return str(uid)

    def said(self, word):
        return [c for c in self.commands if word in c.upper()]

    def assert_only_read(self):
        assert self.said("EXAMINE") and not [
            c for c in self.commands
            if re.match(r"(UID )?(SELECT|STORE|COPY|MOVE|EXPUNGE|DELETE|APPEND|CLOSE|CREATE|RENAME)\b", c, re.I)
        ]
        for c in self.said("FETCH"):
            assert "BODY.PEEK[" in c and "BODY[" not in c and "RFC822" not in c

    # --- the server's side ---

    def _talk(self, rfile, wfile):
        def send(line):
            wfile.write(line if isinstance(line, bytes) else line.encode() + b"\r\n")

        send("* OK ready")
        while raw := rfile.readline():
            tag, _, command = raw.decode().strip().partition(" ")
            self.commands.append(command)
            verb = command.upper()
            if self.drop_next and verb.startswith("UID"):
                self.drop_next = False
                return
            if verb == "CAPABILITY":
                send("* CAPABILITY IMAP4rev1")
            elif verb.startswith("LOGIN"):
                reply = self.login_reply or ("" if command == f'LOGIN {USER} "{PASSWORD}"' else "NO [AUTHENTICATIONFAILED] Invalid credentials")
                if reply:
                    send(f"{tag} {reply}")
                    continue
            elif verb.startswith("EXAMINE"):
                send(f"* {len(self.inbox)} EXISTS")
                send(f"{tag} OK [READ-ONLY] done")
                continue
            elif verb.startswith("UID SEARCH SINCE"):
                if self.on_look:
                    self.on_look()
                send("* SEARCH " + " ".join(str(uid) for uid, *_ in self.inbox))
            elif verb.startswith("UID FETCH"):
                wanted = {int(u) for u in command.split()[2].split(",")}
                for i, (uid, at, message) in enumerate(self.inbox, 1):
                    if uid not in wanted:
                        continue
                    at = at.astimezone(timezone(timedelta(hours=5, minutes=30)))
                    date = f"{at.day:2d}-{MONTHS[at.month - 1]}-{at.year} {at:%H:%M:%S} +0530"
                    if "HEADER.FIELDS" in verb:
                        head = re.split(rb"\r?\n\r?\n", message, maxsplit=1)[0] + b"\r\n\r\n"
                        # This server puts the UID after the text, which is allowed.
                        send(f'* {i} FETCH (INTERNALDATE "{date}" BODY[HEADER.FIELDS (FROM SUBJECT AUTHENTICATION-RESULTS)] {{{len(head)}}}')
                        send(head)
                        send(f" UID {uid})")
                    else:
                        size = int(re.search(r"<0\.(\d+)>", command)[1])
                        send(f"* {i} FETCH (UID {uid} BODY[]<0> {{{len(message[:size])}}}")
                        send(message[:size])
                        send(")")
            elif verb == "LOGOUT":
                send("* BYE")
                send(f"{tag} OK done")
                return
            else:
                send(f"{tag} BAD not in this pretend server")
                continue
            send(f"{tag} OK done")
