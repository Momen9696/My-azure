"""Shared fixtures. Unit tests never read a developer .env or call Azure DevOps."""

from __future__ import annotations

import os

import pytest

from utils.redaction import clear_secrets

PAT = "unit-test-pat-value"


@pytest.fixture(autouse=True)
def isolated_azure_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith("AZDO_"):
            monkeypatch.delenv(name, raising=False)
    clear_secrets()
    yield
    clear_secrets()
