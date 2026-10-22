"""Shared text and number parsing for Azure DevOps payloads."""

from __future__ import annotations


def as_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def as_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def parse_tags(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in value.split(";") if part.strip()]
    if isinstance(value, list):
        tags: list[str] = []
        for item in value:
            if isinstance(item, dict) and item.get("name"):
                tags.append(str(item["name"]).strip())
            elif isinstance(item, str) and item.strip():
                tags.append(item.strip())
        return tags
    return []


def parse_identity(value: object) -> tuple[str | None, str | None]:
    if isinstance(value, dict):
        display = value.get("displayName") or value.get("uniqueName")
        unique = value.get("uniqueName")
        return (str(display) if display else None, str(unique) if unique else None)
    if isinstance(value, str) and value.strip():
        if "<" in value and ">" in value:
            display = value.split("<", 1)[0].strip()
            unique = value.split("<", 1)[1].split(">", 1)[0].strip()
            return display or unique or None, unique or None
        return value.strip(), None
    return None, None


def values_from(payload: object) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        value = payload.get("value")
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []
