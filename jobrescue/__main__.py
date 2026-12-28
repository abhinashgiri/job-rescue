"""`python -m jobrescue [--port N] [--no-open]`: serve the app on this computer only."""

from __future__ import annotations

import argparse
import logging
import os
import socket
import webbrowser

import uvicorn

from . import config

HOST = "127.0.0.1"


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
    parser = argparse.ArgumentParser(prog="python -m jobrescue", description="Run Job Rescue on this computer.")
    parser.add_argument("--port", type=_port, default=config.DEFAULT_PORT)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    return parser.parse_args(argv)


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


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    url = f"http://{HOST}:{args.port}"
    os.environ["JOBRESCUE_BASE_URL"] = url
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    from .app import create_app

    print(banner(url), flush=True)
    server = _Server(
        uvicorn.Config(
            create_app(),
            host=HOST,
            port=args.port,
            log_level="warning",
            # A stuck connection must not block Ctrl+C.
            timeout_graceful_shutdown=2,
        )
    )
    server.open_url = "" if args.no_open else url
    try:
        server.run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
