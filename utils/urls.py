"""Filename helpers. API path encoding lives on the HTTP client."""

from __future__ import annotations

import re
from datetime import datetime, timezone


def report_filename(sprint_name: str, when: datetime, extension: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", sprint_name).strip("-") or "sprint"
    slug = slug[:80]
    moment = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
    day = moment.astimezone(timezone.utc).strftime("%Y%m%d")
    clean_extension = extension.lstrip(".")
    return f"sprint-report-{slug}-{day}.{clean_extension}"
