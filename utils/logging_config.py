"""Application logging that cannot emit a personal access token."""

from __future__ import annotations

import logging

from utils.redaction import RedactionFilter

_CONFIGURED = False


def configure_logging() -> logging.Logger:
    global _CONFIGURED
    logger = logging.getLogger("sprint_intelligence")
    logger.setLevel(logging.INFO)
    if not _CONFIGURED:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handler.addFilter(RedactionFilter())
        logger.addHandler(handler)
        logger.addFilter(RedactionFilter())
        _CONFIGURED = True
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"sprint_intelligence.{name}")
