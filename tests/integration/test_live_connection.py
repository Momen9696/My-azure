"""Live Azure DevOps checks.

These tests are excluded from the default suite. Set AZDO_RUN_INTEGRATION=1
and provide AZDO_ORGANIZATION and AZDO_PAT to run them.
"""

import os

import pytest

from services.azure_devops_client import AzureDevOpsClient
from services.project_service import list_projects

pytestmark = pytest.mark.integration


@pytest.mark.skipif(os.getenv("AZDO_RUN_INTEGRATION") != "1", reason="Set AZDO_RUN_INTEGRATION=1 to call Azure DevOps.")
def test_live_project_list_is_read_only():
    from config.settings import load_settings

    config = load_settings()
    target = config.connection_for()
    client = AzureDevOpsClient(target.base_url, config.require_pat())
    projects = list_projects(client)
    assert isinstance(projects, list)
