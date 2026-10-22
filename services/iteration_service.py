"""Team iterations, working days, and area paths."""

from __future__ import annotations

from datetime import date

from models.sprint import Iteration
from services.parsing import values_from
from services.wiql import area_clauses_from_payload
from utils.dates import parse_date_only


def list_iterations(client, project: str, team: str) -> list[Iteration]:
    result = client.get(project, team, "_apis", "work", "teamsettings", "iterations")
    iterations: list[Iteration] = []
    for entry in values_from(result.body):
        attributes = entry.get("attributes") if isinstance(entry.get("attributes"), dict) else {}
        name = str(entry.get("name") or "")
        path = str(entry.get("path") or "")
        iteration_id = str(entry.get("id") or "")
        if not iteration_id or not name:
            continue
        if not path:
            path = f"{project}\\{name}"
        time_frame = attributes.get("timeFrame")
        iterations.append(
            Iteration(
                id=iteration_id,
                name=name,
                path=path,
                start_date=parse_date_only(attributes.get("startDate")),
                finish_date=parse_date_only(attributes.get("finishDate")),
                time_frame=str(time_frame).casefold() if isinstance(time_frame, str) else None,
                url=entry.get("url") if isinstance(entry.get("url"), str) else None,
            )
        )
    return sort_iterations(iterations)


def sort_iterations(iterations: list[Iteration]) -> list[Iteration]:
    rank = {"current": 0, "future": 1, "past": 2}

    def key(item: Iteration):
        return (
            rank.get(item.time_frame or "", 3),
            item.start_date is None,
            item.start_date or date.min,
            item.name,
        )

    return sorted(iterations, key=key)


def get_team_settings(client, project: str, team: str) -> dict:
    result = client.get(project, team, "_apis", "work", "teamsettings")
    body = result.body
    return body if isinstance(body, dict) else {}


def get_team_area_clauses(client, project: str, team: str) -> list[tuple[str, bool]]:
    result = client.get(project, team, "_apis", "work", "teamsettings", "teamfieldvalues")
    body = result.body if isinstance(result.body, dict) else {}
    return area_clauses_from_payload(body)


def working_day_names(settings_payload: dict) -> list[str]:
    raw = settings_payload.get("workingDays")
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if isinstance(item, str)]
