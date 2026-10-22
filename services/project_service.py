"""Projects and teams."""

from __future__ import annotations

from models.sprint import ProjectInfo, TeamInfo
from services.parsing import values_from


def list_projects(client) -> list[ProjectInfo]:
    projects: list[ProjectInfo] = []
    seen_tokens: set[str] = set()
    token: str | None = None
    while True:
        params: dict[str, object] = {"$top": 100}
        if token:
            params["continuationToken"] = token
        result = client.get("_apis", "projects", params=params)
        for entry in values_from(result.body):
            name = entry.get("name")
            project_id = entry.get("id")
            if name and project_id:
                projects.append(ProjectInfo(id=str(project_id), name=str(name), state=_text(entry.get("state"))))
        next_token = result.header("x-ms-continuationtoken") if hasattr(result, "header") else None
        if not next_token or next_token in seen_tokens:
            break
        seen_tokens.add(next_token)
        token = next_token
    return projects


def list_teams(client, project: str) -> list[TeamInfo]:
    teams: list[TeamInfo] = []
    skip = 0
    page_size = 100
    while skip < 5000:
        result = client.get(
            "_apis",
            "projects",
            project,
            "teams",
            params={"$top": page_size, "$skip": skip},
        )
        page = values_from(result.body)
        for entry in page:
            name = entry.get("name")
            team_id = entry.get("id")
            if name and team_id:
                teams.append(TeamInfo(id=str(team_id), name=str(name), description=_text(entry.get("description"))))
        if len(page) < page_size:
            break
        skip += len(page)
    return teams


def _text(value: object) -> str | None:
    return str(value) if isinstance(value, str) and value else None
