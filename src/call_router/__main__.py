"""Run the router: ``call-router`` or ``python -m call_router``."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import uvicorn

from .app import create_app
from .config import ConfigError, Settings


def load_dotenv(path: Path) -> None:
    """Minimal .env reader. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        value = value.strip().strip("'\"")
        os.environ.setdefault(name.strip(), value)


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
    app = create_app(settings)
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        ws_max_size=settings.max_message_bytes,
        proxy_headers=True,
    )


if __name__ == "__main__":
    main()
