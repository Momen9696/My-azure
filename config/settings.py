"""Environment-backed settings.

A personal access token is a SecretStr. Its value is never part of the
connection target, and Settings repr does not reveal it.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlparse

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConfigError(ValueError):
    """The environment cannot be used to call Azure DevOps."""


def split_csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def normalized_set(values: list[str]) -> set[str]:
    return {item.casefold() for item in values}


@dataclass(frozen=True)
class ConnectionTarget:
    organization: str
    base_url: str
    ignored_path: bool = False


def parse_organization(raw_value: str) -> ConnectionTarget:
    """Accept an organization name or an HTTPS organization URL.

    `fabrikam` and `https://dev.azure.com/fabrikam` both become
    `https://dev.azure.com/fabrikam`. A project segment on that URL is ignored
    so the selected project stays explicit. Other HTTPS hosts keep their
    collection path for Azure DevOps Server.
    """
    raw = (raw_value or "").strip().rstrip("/")
    if not raw:
        raise ConfigError("Set AZDO_ORGANIZATION to an organization name or HTTPS URL.")
    if raw.lower().startswith("http://"):
        raise ConfigError("Azure DevOps URLs must use HTTPS.")
    if "://" not in raw:
        if any(char in raw for char in "/\\ @"):
            raise ConfigError("Organization must be a name or an https URL, without credentials.")
        return ConnectionTarget(organization=raw, base_url=f"https://dev.azure.com/{raw}")

    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ConfigError("Organization URL must be an https URL.")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise ConfigError("Do not put credentials in the organization URL. Set AZDO_PAT instead.")
    host = parsed.netloc
    parts = [part for part in parsed.path.split("/") if part]
    if host == "dev.azure.com" or host.endswith(".dev.azure.com"):
        if not parts:
            raise ConfigError("The dev.azure.com URL must include the organization name.")
        return ConnectionTarget(
            organization=parts[0],
            base_url=f"https://{host}/{parts[0]}",
            ignored_path=len(parts) > 1,
        )
    if host.endswith(".visualstudio.com"):
        organization = host.split(".")[0]
        return ConnectionTarget(
            organization=organization,
            base_url=f"https://{host}",
            ignored_path=bool(parts),
        )
    if not parts:
        raise ConfigError("A server URL must include the collection path.")
    return ConnectionTarget(
        organization=parts[-1],
        base_url=f"https://{host}/{'/'.join(parts)}",
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    azdo_organization: str = ""
    azdo_project: str = ""
    azdo_team: str = ""
    azdo_pat: SecretStr = SecretStr("")
    azdo_display_timezone: str = "UTC"
    azdo_iteration_scope: str = "under"
    azdo_scope_team_areas: bool = True
    azdo_work_item_types: str = ""
    azdo_complete_categories: str = "Completed,Resolved"
    azdo_active_categories: str = "InProgress"
    azdo_new_categories: str = "Proposed"
    azdo_removed_categories: str = "Removed"
    azdo_resolved_states: str = "Resolved"
    azdo_closed_states: str = "Closed,Done,Completed"
    azdo_blocked_tag: str = "Blocked"
    azdo_blocked_states: str = ""
    azdo_bug_types: str = "Bug"
    azdo_estimate_types: str = "Task"
    azdo_risk_stale_active_days: float = 7
    azdo_risk_reopen_threshold: int = 2
    azdo_risk_high_priority_max: int = 2
    azdo_api_version: str = "7.1"
    azdo_request_timeout: float = 30
    azdo_max_retries: int = 3

    @field_validator("azdo_iteration_scope")
    @classmethod
    def _scope(cls, value: str) -> str:
        normalized = value.strip().casefold()
        if normalized not in {"under", "exact"}:
            raise ValueError("AZDO_ITERATION_SCOPE must be 'under' or 'exact'.")
        return normalized

    @field_validator("azdo_risk_stale_active_days")
    @classmethod
    def _stale_days(cls, value: float) -> float:
        if value < 0:
            raise ValueError("AZDO_RISK_STALE_ACTIVE_DAYS cannot be negative.")
        return value

    @field_validator("azdo_risk_reopen_threshold", "azdo_risk_high_priority_max", "azdo_max_retries")
    @classmethod
    def _non_negative_int(cls, value: int) -> int:
        if value < 0:
            raise ValueError("Risk thresholds and retry counts cannot be negative.")
        return value

    def connection_for(self, organization: str | None = None) -> ConnectionTarget:
        return parse_organization(self.azdo_organization if organization is None else organization)

    def require_pat(self, override: str | None = None) -> str:
        token = (override or "").strip() or self.azdo_pat.get_secret_value().strip()
        if not token:
            raise ConfigError(
                "No personal access token is configured. Set AZDO_PAT or enter a token in the "
                "connection form. Create it with Work Items (Read) and Project and Team (Read)."
            )
        return token

    @property
    def work_item_types(self) -> list[str]:
        return split_csv(self.azdo_work_item_types)

    @property
    def complete_categories(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_complete_categories))

    @property
    def active_categories(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_active_categories))

    @property
    def new_categories(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_new_categories))

    @property
    def removed_categories(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_removed_categories))

    @property
    def resolved_states(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_resolved_states))

    @property
    def closed_states(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_closed_states))

    @property
    def blocked_states(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_blocked_states))

    @property
    def bug_types(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_bug_types))

    @property
    def estimate_types(self) -> set[str]:
        return normalized_set(split_csv(self.azdo_estimate_types))


def load_settings() -> Settings:
    return Settings()
