import pytest
from pydantic import SecretStr, ValidationError

from config.settings import ConfigError, Settings, parse_organization


def settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_missing_organization_and_pat():
    config = settings()
    with pytest.raises(ConfigError):
        config.connection_for()
    with pytest.raises(ConfigError):
        config.require_pat()


def test_secret_is_hidden_from_repr():
    config = settings(azdo_organization="fabrikam", azdo_pat=SecretStr("unit-test-pat-value"))
    assert "unit-test-pat-value" not in repr(config)
    assert config.require_pat() == "unit-test-pat-value"


def test_organization_name_and_urls():
    assert parse_organization("fabrikam").base_url == "https://dev.azure.com/fabrikam"
    cloud = parse_organization("https://dev.azure.com/fabrikam/MyProject")
    assert cloud.organization == "fabrikam"
    assert cloud.base_url == "https://dev.azure.com/fabrikam"
    assert cloud.ignored_path is True
    visual = parse_organization("https://fabrikam.visualstudio.com")
    assert visual.base_url == "https://fabrikam.visualstudio.com"
    server = parse_organization("https://tfs.example.com/tfs/DefaultCollection")
    assert server.base_url == "https://tfs.example.com/tfs/DefaultCollection"


def test_rejects_http_and_embedded_credentials():
    with pytest.raises(ConfigError):
        parse_organization("http://dev.azure.com/fabrikam")
    with pytest.raises(ConfigError):
        parse_organization("https://user:token@dev.azure.com/fabrikam")


def test_iteration_scope_and_thresholds():
    assert settings(azdo_iteration_scope="UNDER").azdo_iteration_scope == "under"
    with pytest.raises(ValidationError):
        settings(azdo_iteration_scope="children")
    with pytest.raises(ValidationError):
        settings(azdo_risk_stale_active_days=-1)
    config = settings(azdo_work_item_types="Bug, Task")
    assert config.work_item_types == ["Bug", "Task"]
    assert "resolved" in config.complete_categories
