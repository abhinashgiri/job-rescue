"""Data directory, typed settings/profile/filters access, and the local secret store.

FOUNDATION file: see ARCHITECTURE.md before changing.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Optional

from .models import Filters, Profile, Settings

APP_NAME = "Job Rescue"
VERSION = "0.3.0"
DEFAULT_PORT = 8787
KEYRING_SERVICE = "jobrescue"
API_KEY_SECRET = "anthropic_api_key"


# --- paths ------------------------------------------------------------------


def data_dir() -> Path:
    root = os.environ.get("JOBRESCUE_HOME")
    path = Path(root).expanduser() if root else Path.home() / ".jobrescue"
    path.mkdir(parents=True, exist_ok=True)
    return path


def base_url() -> str:
    """Where this app is served (used to build links to the built-in practice board)."""
    return os.environ.get("JOBRESCUE_BASE_URL", f"http://127.0.0.1:{DEFAULT_PORT}").rstrip("/")


def db_path() -> Path:
    return data_dir() / "jobrescue.db"


def _subdir(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def resumes_dir() -> Path:
    return _subdir("resumes")


def screenshots_dir() -> Path:
    return _subdir("screenshots")


def browser_profile_dir() -> Path:
    return _subdir("browser-profile")


# --- server mode ------------------------------------------------------------
#
# The default is a local app on 127.0.0.1 with no login. With JOBRESCUE_MODE=server the
# app may be reached from the internet, so it requires a password login, answers only
# for the public host names it is told about, and shows the apply agent's browser
# through a remote view inside the page. See "Server mode" in ARCHITECTURE.md.

MIN_SERVER_PASSWORD_LENGTH = 12


def server_mode() -> bool:
    return os.environ.get("JOBRESCUE_MODE", "").strip().lower() == "server"


def server_password() -> str:
    """The login password for server mode, set by whoever deploys it (never stored by the app)."""
    return os.environ.get("JOBRESCUE_PASSWORD", "")


def public_hosts() -> list[str]:
    """Host names (no scheme, no port) the server answers for, besides loopback."""
    names: list[str] = []
    for var in ("JOBRESCUE_PUBLIC_HOST", "RAILWAY_PUBLIC_DOMAIN"):
        for part in os.environ.get(var, "").split(","):
            name = part.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0].split(":")[0]
            if name and name not in names:
                names.append(name)
    return names


def vnc_address() -> tuple[str, int]:
    """Where the container's VNC server for the agent's browser listens (loopback only)."""
    try:
        port = int(os.environ.get("JOBRESCUE_VNC_PORT", "5900"))
    except ValueError:
        port = 5900
    return ("127.0.0.1", port)


def vnc_password_configured() -> bool:
    return bool(os.environ.get("JOBRESCUE_VNC_PASSWORD_FILE"))


def vnc_password() -> str:
    """The VNC server's password for this container start (deploy/entrypoint.sh writes the
    file); empty when no file is configured or it cannot be read."""
    path = os.environ.get("JOBRESCUE_VNC_PASSWORD_FILE")
    if not path:
        return ""
    try:
        return Path(path).read_text("utf-8").strip()
    except (OSError, ValueError):
        return ""


def browser_view_enabled() -> bool:
    return server_mode() and os.environ.get("JOBRESCUE_BROWSER_VIEW", "1") != "0"


# --- settings / profile / filters -------------------------------------------


def get_settings() -> Settings:
    from . import db

    settings = Settings.model_validate(db.kv_get("settings", {}) or {})
    settings.credential_source = credential_source()
    settings.api_key_set = bool(settings.credential_source)
    return settings


def save_settings(settings: Settings) -> Settings:
    from . import db

    db.kv_set("settings", settings.model_dump(exclude={"api_key_set", "credential_source"}))
    return get_settings()


def get_profile() -> Profile:
    from . import db

    return Profile.model_validate(db.kv_get("profile", {}) or {})


def save_profile(profile: Profile) -> Profile:
    from . import db

    db.kv_set("profile", profile.model_dump())
    return profile


def get_filters() -> Filters:
    from . import db

    return Filters.model_validate(db.kv_get("filters", {}) or {})


def save_filters(filters: Filters) -> Filters:
    from . import db

    db.kv_set("filters", filters.model_dump())
    return filters


# --- secret store -----------------------------------------------------------
#
# Secrets (the Claude API key, passwords of accounts the agent creates on employer
# sites) go to the OS keychain through `keyring` when one is usable, otherwise to
# `secrets.json` in the data dir with mode 0600. They never go to the database, the
# logs, the frontend or the model.


def _keyring():
    if os.environ.get("JOBRESCUE_NO_KEYRING"):
        return None
    try:
        import keyring
        from keyring.backends import fail

        backend = keyring.get_keyring()
        if isinstance(backend, fail.Keyring):
            return None
        # Chained/null backends on headless boxes report a priority <= 0.
        if getattr(backend, "priority", 1) <= 0:
            return None
        return keyring
    except Exception:
        return None


def _secrets_file() -> Path:
    return data_dir() / "secrets.json"


def _read_file_secrets() -> dict[str, str]:
    path = _secrets_file()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _write_file_secrets(secrets: dict[str, str]) -> None:
    path = _secrets_file()
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(secrets, handle)
    os.replace(tmp, path)
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def get_secret(name: str) -> Optional[str]:
    kr = _keyring()
    if kr is not None:
        try:
            value = kr.get_password(KEYRING_SERVICE, name)
            if value is not None:
                return value
        except Exception:
            pass
    return _read_file_secrets().get(name)


def set_secret(name: str, value: str) -> None:
    kr = _keyring()
    if kr is not None:
        try:
            kr.set_password(KEYRING_SERVICE, name, value)
            return
        except Exception:
            pass
    secrets = _read_file_secrets()
    secrets[name] = value
    _write_file_secrets(secrets)


def delete_secret(name: str) -> None:
    kr = _keyring()
    if kr is not None:
        try:
            kr.delete_password(KEYRING_SERVICE, name)
        except Exception:
            pass
    secrets = _read_file_secrets()
    if name in secrets:
        del secrets[name]
        _write_file_secrets(secrets)


def _ant_profile_dir() -> Path:
    """Where `ant auth login` keeps its profiles (the Python SDK reads the same place)."""
    custom = os.environ.get("ANTHROPIC_CONFIG_DIR")
    if custom:
        return Path(custom).expanduser()
    if os.name == "nt" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "Anthropic"
    return Path.home() / ".config" / "anthropic"


def credential_source() -> str:
    """Which Claude credential the app would use: "saved" (entered in the app),
    "environment" (ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN), "profile" (an
    `ant auth login` sign-in), or "" when none is visible. Never returns the secret."""
    if get_secret(API_KEY_SECRET):
        return "saved"
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return "environment"
    try:
        if os.environ.get("ANTHROPIC_PROFILE") or any((_ant_profile_dir() / "credentials").glob("*.json")):
            return "profile"
    except OSError:
        pass
    return ""


def has_api_key() -> bool:
    """True when the app can find a Claude credential without asking the user."""
    return bool(credential_source())
