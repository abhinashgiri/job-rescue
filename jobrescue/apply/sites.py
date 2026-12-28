"""Which sites the agent may act on during one application."""

from __future__ import annotations

from ipaddress import ip_address
from urllib.parse import SplitResult, urlsplit

from .. import config
from ..models import Job

# Hosted application forms of each job board, by registrable host.
ATS_SITES: dict[str, tuple[str, ...]] = {
    "greenhouse": ("greenhouse.io",),
    "lever": ("lever.co",),
    "ashby": ("ashbyhq.com",),
    "smartrecruiters": ("smartrecruiters.com",),
    "workable": ("workable.com",),
    "recruitee": ("recruitee.com",),
    "workday": ("myworkdayjobs.com", "myworkdaysite.com"),
    "eightfold": ("eightfold.ai",),
    "oracle": ("oraclecloud.com",),
    "amazon": ("amazon.jobs",),
    "atlassian": ("atlassian.com",),
    "gem": ("gem.com",),
}

# "Sign in with ..." hosts: never part of an application.
SIGN_IN_HOSTS = (
    "accounts.google.com", "appleid.apple.com", "login.microsoftonline.com", "login.live.com",
    "facebook.com", "linkedin.com", "indeed.com", "github.com",
)

# Two-label public suffixes ("acme.co.in"), without shipping the whole suffix list.
_SECOND_LEVEL = {"co", "com", "org", "net", "gov", "ac", "edu", "ne", "or", "go", "gen", "firm", "ind", "nic", "res"}
# Hosting services where every subdomain belongs to someone else.
_SHARED_HOSTS = {
    "github.io", "gitlab.io", "vercel.app", "netlify.app", "herokuapp.com", "pages.dev", "workers.dev",
    "web.app", "firebaseapp.com", "azurewebsites.net", "cloudfront.net", "amazonaws.com", "onrender.com",
    "webflow.io", "wixsite.com", "wordpress.com", "blogspot.com", "notion.site", "bubbleapps.io", "zohorecruit.com",
}


def _split(url: str) -> SplitResult:
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises on a bad port
        return parts
    except ValueError:
        return urlsplit("")


def host_of(url: str) -> str:
    return (_split(url).hostname or "").rstrip(".").lower()


def is_loopback(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def registrable(host: str) -> str:
    """The part of a host name one organisation controls (a close approximation)."""
    host = host.rstrip(".").lower()
    try:
        ip_address(host)
        return host
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) <= 2:
        return host
    last_two = ".".join(labels[-2:])
    if last_two in _SHARED_HOSTS or (len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL):
        return ".".join(labels[-3:])
    return last_two


def site_key(url: str) -> str:
    """What the allowlist compares: registrable host, plus the port on this computer."""
    parts = _split(url)
    host = host_of(url)
    if parts.scheme not in ("http", "https") or not host:
        return ""
    if is_loopback(host):
        return f"loopback:{parts.port or (443 if parts.scheme == 'https' else 80)}"
    return registrable(host)


def is_app_itself(url: str) -> bool:
    """True for Job Rescue's own pages. The agent must never operate its own controls,
    so only the practice board under /demo may ever be opened there."""
    key = site_key(url)
    if not key.startswith("loopback:") or key != site_key(config.base_url()):
        return False
    path = _split(url).path
    return not (path == "/demo" or path.startswith("/demo/"))


def is_sign_in_host(url: str) -> bool:
    host = host_of(url)
    return any(host == h or host.endswith("." + h) for h in SIGN_IN_HOSTS)


class SiteAllowlist:
    def __init__(self, job: Job) -> None:
        self._sites = {site_key(u) for u in (job.url, job.apply_url) if u}
        self._sites.update(ATS_SITES.get(job.ats, ()))
        self._sites.discard("")

    def allows(self, url: str) -> bool:
        key = site_key(url)
        return bool(key) and key in self._sites and not is_app_itself(url)

    def allow(self, url: str) -> bool:
        """Add the site of `url` for this run (the user agreed). False when it can never be added."""
        key = site_key(url)
        if not key or is_app_itself(url):
            return False
        self._sites.add(key)
        return True
