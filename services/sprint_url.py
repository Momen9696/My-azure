"""Parse an Azure DevOps sprint page URL into the values the API needs."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote, urlparse

from config.settings import ConfigError
from models.sprint import Iteration, TeamInfo
from services.iteration_service import list_iterations
from services.project_service import list_teams


@dataclass(frozen=True)
class SprintLink:
    organization: str
    base_url: str
    project: str
    team: str
    iteration_path: str


def parse_sprint_url(raw_value: str) -> SprintLink:
    """Read organization, project, team, and iteration path from a sprint URL.

    Browser sprint pages look like
    ``https://dev.azure.com/{org}/{project}/_sprints/taskboard/{team}/{iteration path}``.
    The iteration path uses ``/`` in the URL and ``\\`` in Azure DevOps.
    """
    raw = (raw_value or "").strip()
    if not raw:
        raise ConfigError("Paste the full sprint URL from the browser address bar.")
    if raw.lower().startswith("http://"):
        raise ConfigError("Sprint URLs must use HTTPS.")
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ConfigError("Paste a full https sprint URL.")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ConfigError("Do not put credentials in the sprint URL. Enter the personal access token separately.")

    parts = [unquote(part) for part in parsed.path.split("/") if part]
    marker = next((index for index, part in enumerate(parts) if part.casefold() == "_sprints"), None)
    if marker is None:
        raise ConfigError("The URL must be a sprint page and include /_sprints/.")
    if marker < 1:
        raise ConfigError("The sprint URL must include the project name before /_sprints/.")

    project = parts[marker - 1]
    tail = parts[marker + 1 :]
    if len(tail) < 3:
        raise ConfigError("Open one sprint so the URL includes the team and the sprint path after /_sprints/.")
    _view, team, *iteration_parts = tail
    if not team.strip() or not project.strip() or any(not part.strip() for part in iteration_parts):
        raise ConfigError("The sprint URL is missing the project, team, or sprint path.")

    host = parsed.netloc
    collection = parts[: marker - 1]
    if host == "dev.azure.com" or host.endswith(".dev.azure.com"):
        if len(collection) != 1:
            raise ConfigError("The dev.azure.com sprint URL must include the organization name.")
        organization = collection[0]
        base_url = f"https://{host}/{organization}"
    elif host.endswith(".visualstudio.com"):
        organization = host.split(".")[0]
        base_url = f"https://{host}"
    else:
        if not collection:
            raise ConfigError("A server sprint URL must include the collection path before the project.")
        organization = collection[-1]
        base_url = f"https://{host}/{'/'.join(collection)}"

    return SprintLink(
        organization=organization,
        base_url=base_url,
        project=project,
        team=team,
        iteration_path="\\".join(iteration_parts),
    )


def match_team(teams: list[TeamInfo], name_or_id: str) -> TeamInfo | None:
    folded = name_or_id.casefold()
    matches = [team for team in teams if team.name.casefold() == folded or team.id.casefold() == folded]
    if len(matches) == 1:
        return matches[0]
    return None


def match_iteration(iterations: list[Iteration], iteration_path: str) -> Iteration | None:
    wanted = _path_key(iteration_path)
    exact = [item for item in iterations if _path_key(item.path) == wanted]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    suffix = [item for item in iterations if _path_key(item.path).endswith("\\" + wanted)]
    if len(suffix) == 1:
        return suffix[0]
    leaf = wanted.split("\\")[-1]
    by_name = [item for item in iterations if item.name.casefold() == leaf]
    if len(by_name) == 1:
        return by_name[0]
    return None


def resolve_sprint(client, link: SprintLink) -> tuple[TeamInfo, Iteration, list[Iteration]]:
    teams = list_teams(client, link.project)
    team = match_team(teams, link.team)
    if team is None:
        raise ConfigError(f"The team '{link.team}' from the URL was not found in project '{link.project}'.")
    iterations = list_iterations(client, link.project, team.name)
    iteration = match_iteration(iterations, link.iteration_path)
    if iteration is None:
        raise ConfigError(
            f"No sprint on team '{team.name}' matches '{link.iteration_path.replace(chr(92), '/')}'. "
            "Open that sprint in Azure DevOps and copy the address bar."
        )
    return team, iteration, iterations


def _path_key(path: str) -> str:
    return path.strip().replace("/", "\\").strip("\\").casefold()
