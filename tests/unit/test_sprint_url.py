import pytest

from config.settings import ConfigError
from models.sprint import Iteration, TeamInfo
from services.sprint_url import match_iteration, match_team, parse_sprint_url


def test_dev_azure_sprint_url():
    link = parse_sprint_url(
        "https://dev.azure.com/fabrikam/Fabrikam%20Fiber/_sprints/taskboard/"
        "Fabrikam%20Fiber%20Team/Fabrikam%20Fiber/Sprint%201?workitem=12"
    )
    assert link.organization == "fabrikam"
    assert link.base_url == "https://dev.azure.com/fabrikam"
    assert link.project == "Fabrikam Fiber"
    assert link.team == "Fabrikam Fiber Team"
    assert link.iteration_path == "Fabrikam Fiber\\Sprint 1"


def test_visualstudio_and_server_sprint_urls():
    visual = parse_sprint_url(
        "https://fabrikam.visualstudio.com/Fabrikam%20Fiber/_sprints/backlog/"
        "Fiber%20Team/Fabrikam%20Fiber/Release%201/Sprint%202"
    )
    assert visual.organization == "fabrikam"
    assert visual.base_url == "https://fabrikam.visualstudio.com"
    assert visual.iteration_path == "Fabrikam Fiber\\Release 1\\Sprint 2"

    server = parse_sprint_url(
        "https://tfs.example.com/tfs/DefaultCollection/Fabrikam/_sprints/taskboard/Team/Fabrikam/Sprint%201"
    )
    assert server.organization == "DefaultCollection"
    assert server.base_url == "https://tfs.example.com/tfs/DefaultCollection"
    assert server.project == "Fabrikam"
    assert server.team == "Team"


def test_sprint_url_rejects_incomplete_or_unsafe_values():
    with pytest.raises(ConfigError):
        parse_sprint_url("https://dev.azure.com/fabrikam/Fabrikam")
    with pytest.raises(ConfigError):
        parse_sprint_url("https://dev.azure.com/fabrikam/Fabrikam/_sprints/directory")
    with pytest.raises(ConfigError):
        parse_sprint_url("http://dev.azure.com/fabrikam/Fabrikam/_sprints/taskboard/Team/Fabrikam/Sprint%201")
    with pytest.raises(ConfigError):
        parse_sprint_url(
            "https://user:token@dev.azure.com/fabrikam/Fabrikam/_sprints/taskboard/Team/Fabrikam/Sprint%201"
        )


def test_match_team_and_iteration():
    teams = [TeamInfo(id="abc", name="Fiber Team")]
    assert match_team(teams, "fiber team").name == "Fiber Team"
    assert match_team(teams, "ABC").id == "abc"
    assert match_team(teams, "Other") is None

    sprint = Iteration(
        id="1",
        name="Sprint 1",
        path="\\Fabrikam Fiber\\Sprint 1",
        start_date=None,
        finish_date=None,
        time_frame="current",
    )
    other = Iteration(
        id="2",
        name="Sprint 1",
        path="\\Other\\Sprint 1",
        start_date=None,
        finish_date=None,
        time_frame="past",
    )
    assert match_iteration([sprint], "Fabrikam Fiber\\Sprint 1").id == "1"
    assert match_iteration([sprint, other], "Sprint 1") is None
    assert match_iteration([sprint], "Sprint 1").id == "1"
