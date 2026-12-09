"""Log hygiene for the HTTP and WebSocket server.

At ``LOG_LEVEL=debug`` uvicorn's websocket layer logs every frame it receives, as
``< TEXT '{"event": "media", ...}'`` and ``< BINARY ...``. Those lines carry fragments of the
caller's audio and the per-call stream token from Twilio's ``start`` message. They are dropped
here, before any handler sees them.
"""

from __future__ import annotations

import logging

FRAME_PREFIXES = ("< TEXT", "< BINARY")
LOGGERS = ("uvicorn", "uvicorn.error")


class DropFrameLines(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not record.getMessage().startswith(FRAME_PREFIXES)


_FILTER = DropFrameLines()


def install_log_filters() -> None:
    """Attach the filter to the uvicorn loggers. Safe to call more than once.

    Call it after ``uvicorn.Config(...)`` is built: the constructor sets up uvicorn's own
    logging, and this must come last.
    """
    for name in LOGGERS:
        logger = logging.getLogger(name)
        if _FILTER not in logger.filters:
            logger.addFilter(_FILTER)


def remove_log_filters() -> None:
    for name in LOGGERS:
        logging.getLogger(name).removeFilter(_FILTER)
