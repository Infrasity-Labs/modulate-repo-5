"""Run the router: ``call-router`` or ``python -m call_router``."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import uvicorn

from .app import create_app
from .config import ConfigError, Settings
from .logsetup import install_log_filters


def _parse_dotenv_value(raw: str) -> str:
    """Quoted values keep everything inside the quotes. Unquoted values end at a ``#`` that follows a space."""
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        end = raw.find(raw[0], 1)
        if end != -1:
            return raw[1:end]
        return raw[1:]
    for index, char in enumerate(raw):
        if char == "#" and (index == 0 or raw[index - 1] in " \t"):
            return raw[:index].rstrip()
    return raw


def load_dotenv(path: Path) -> None:
    """Minimal .env reader. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        name, _, value = line.partition("=")
        os.environ.setdefault(name.strip(), _parse_dotenv_value(value))


def build_server(settings: Settings) -> uvicorn.Server:
    """The server ``main`` runs, with the frame-line filter installed."""
    config = uvicorn.Config(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        ws_max_size=settings.max_message_bytes,
        proxy_headers=True,
    )
    install_log_filters()  # after Config: its constructor configures uvicorn's loggers
    return uvicorn.Server(config)


def main() -> None:
    load_dotenv(Path(".env"))
    try:
        settings = Settings.from_env(os.environ)
    except ConfigError as exc:
        print("Configuration problems:", file=sys.stderr)
        for line in str(exc).splitlines():
            print(f"  - {line}", file=sys.stderr)
        print("Copy .env.example to .env and fill it in.", file=sys.stderr)
        raise SystemExit(2)

    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    print(f"Twilio voice webhook : {settings.public_base_url.rstrip('/')}/voice   (HTTP POST)")
    print(f"Media stream         : {settings.stream_url}")
    # The token goes after "#", which browsers never send to the server, so it stays out of access logs.
    print(f"Dashboard            : http://{settings.host}:{settings.port}/#token={settings.dashboard_token}")
    if settings.dry_run:
        print("Dry run: TWILIO_ACCOUNT_SID is not set, so review and block actions are logged, not sent.")
    build_server(settings).run()


if __name__ == "__main__":
    main()
