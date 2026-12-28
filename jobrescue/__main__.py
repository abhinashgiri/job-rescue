"""`python -m jobrescue [--port N] [--no-open]`: serve the app on this computer only.

`--server` (or JOBRESCUE_MODE=server) serves it to other machines instead, behind a login.
`python -m jobrescue check` tries out every part of the app once and reports what works.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import sys
import webbrowser
from typing import Any

import uvicorn

from . import config

HOST = "127.0.0.1"
SERVER_HOST = "0.0.0.0"


class _Server(uvicorn.Server):
    """Opens the UI once the port is really listening."""

    open_url: str = ""

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started and self.open_url:
            webbrowser.open(self.open_url)

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        from .api.events import close_streams

        close_streams()
        await super().shutdown(sockets=sockets)


def _port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("must be between 1 and 65535")
    return port


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m jobrescue", description="Run Job Rescue on this computer.",
        epilog="`python -m jobrescue check` tries out every part of the app; see `check --help`.",
    )  # fmt: skip
    parser.add_argument("--port", type=_port, help=f"default {config.DEFAULT_PORT}; in server mode $PORT")
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument("--server", action="store_true", help="hosted mode: listen on all addresses, ask for a login")
    args = parser.parse_args(argv)
    args.server = args.server or config.server_mode()
    if args.port is None:
        # A stray $PORT must not move the local app, so it counts in server mode only.
        value = (os.environ.get("PORT") if args.server else None) or str(config.DEFAULT_PORT)
        try:
            args.port = _port(value)
        except (ValueError, argparse.ArgumentTypeError):
            parser.error("the PORT environment variable must be a number between 1 and 65535")
    return args


def server_password_problem() -> str | None:
    """Why server mode may not start, or None. Never contains the password."""
    length = len(config.server_password())
    if length >= config.MIN_SERVER_PASSWORD_LENGTH:
        return None
    return (
        f"Server mode needs a login password, and JOBRESCUE_PASSWORD is {'too short' if length else 'not set'}.\n"
        f"Set JOBRESCUE_PASSWORD to at least {config.MIN_SERVER_PASSWORD_LENGTH} characters and start again."
    )


CREDENTIALS = {
    "saved": "a key is saved in the app",
    "environment": "using ANTHROPIC_API_KEY from your environment",
    "profile": "using your `ant auth login` sign-in",
    "": "not found (add an API key under Settings)",
}


def banner(url: str) -> str:
    from .api.health import playwright_ready

    lines = [
        f"{config.APP_NAME} {config.VERSION}",
        f"  Open:              {url}",
        f"  Your data:         {config.data_dir()}",
        f"  Claude credential: {CREDENTIALS[config.credential_source()]}",
    ]
    if not playwright_ready():
        lines.append("  One-time setup:    python -m playwright install chromium")
    lines.append("  Press Ctrl+C to stop.")
    return "\n".join(lines)


def server_banner(port: int) -> str:
    hosts = config.public_hosts()
    lines = [
        f"{config.APP_NAME} {config.VERSION} (server mode, login required)",
        f"  Listening on:      {SERVER_HOST}:{port}",
        f"  Answers for:       {', '.join(hosts) if hosts else 'loopback names only'}",
        f"  Your data:         {config.data_dir()}",
        f"  Claude credential: {CREDENTIALS[config.credential_source()]}",
    ]
    if not hosts:
        lines.append(
            "  WARNING: no public host name is set, so only localhost and 127.0.0.1 work.\n"
            "           Set JOBRESCUE_PUBLIC_HOST to the name people open, e.g. jobs.example.com."
        )
    return "\n".join(lines)


def uvicorn_options(server: bool, port: int) -> dict[str, Any]:
    options: dict[str, Any] = {
        "host": SERVER_HOST if server else HOST,
        "port": port,
        "log_level": "warning",
        # A stuck connection must not block Ctrl+C.
        "timeout_graceful_shutdown": 2,
    }
    if server:
        # uvicorn would replace the TCP peer with the first X-Forwarded-For entry, which the
        # client writes itself: "127.0.0.1" there would pass for the agent's own browser, and
        # a new value per try would dodge the login limit. api/session.py reads the headers.
        options["proxy_headers"] = False
    return options


def check(argv: list[str]) -> int:
    """The `check` command; returns the exit code."""
    from . import selfcheck
    from .models import SystemCheckOptions

    parser = argparse.ArgumentParser(
        prog="python -m jobrescue check",
        description="Try out every part of Job Rescue on this machine. Exits with 1 when something failed.",
    )
    parser.add_argument("--no-sources", action="store_true", help="do not contact the job boards")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--claude", action="store_true", help="also test Claude (uses tokens)")
    args = parser.parse_args(argv)
    options = SystemCheckOptions(
        include_sources=not args.no_sources, include_browser=not args.no_browser, include_claude=args.claude
    )
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        return asyncio.run(selfcheck.run_in_terminal(options))
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["check"]:
        sys.exit(check(argv[1:]))
    args = parse_args(argv)
    if args.server:
        os.environ["JOBRESCUE_MODE"] = "server"
        problem = server_password_problem()
        if problem:
            print(problem, file=sys.stderr, flush=True)
            sys.exit(2)
    url = f"http://{HOST}:{args.port}"
    os.environ["JOBRESCUE_BASE_URL"] = url
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    from . import logsetup
    from .app import create_app

    if args.server:
        logsetup.attach_stdout()  # a host shows stdout, and nobody can read the log file there

    print(server_banner(args.port) if args.server else banner(url), flush=True)
    server = _Server(uvicorn.Config(create_app(), **uvicorn_options(args.server, args.port)))
    server.open_url = "" if args.no_open or args.server else url
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        logsetup.detach_stdout()


if __name__ == "__main__":
    main()
