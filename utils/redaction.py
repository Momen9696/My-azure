"""Redact credentials from messages, logs, and exported text."""

from __future__ import annotations

import logging
import re

_MIN_SECRET_LENGTH = 8
_SECRETS: set[str] = set()
_BASIC = re.compile(r"Basic\s+[A-Za-z0-9+/=]+", re.IGNORECASE)
_BEARER = re.compile(r"Bearer\s+\S+", re.IGNORECASE)
_USERINFO = re.compile(r"https://[^/\s:@]+:[^/\s@]+@")


def register_secret(value: str | None) -> None:
    """Remember a credential so later log and export text can drop it."""
    if value and len(value) >= _MIN_SECRET_LENGTH:
        _SECRETS.add(value)


def clear_secrets() -> None:
    _SECRETS.clear()


def sanitize_text(value: object, extra_secrets: list[str] | None = None) -> str:
    text = value if isinstance(value, str) else str(value)
    secrets = set(_SECRETS)
    for secret in extra_secrets or []:
        if secret and len(secret) >= _MIN_SECRET_LENGTH:
            secrets.add(secret)
    for secret in secrets:
        text = text.replace(secret, "[redacted]")
    text = _BASIC.sub("Basic [redacted]", text)
    text = _BEARER.sub("Bearer [redacted]", text)
    text = _USERINFO.sub("https://[redacted]@", text)
    return text


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = sanitize_text(record.getMessage())
        record.args = ()
        return True


def excel_safe(value: object) -> object:
    """Prevent Excel from treating text as a formula.

    openpyxl stores a leading '=' as a formula. Prefix risky text with an
    apostrophe so the cell remains text.
    """
    if not isinstance(value, str):
        return value
    stripped = value.lstrip(" \t")
    if value[:1] in "\t\r\n" or stripped[:1] in "=+-@":
        return "'" + value
    return value
