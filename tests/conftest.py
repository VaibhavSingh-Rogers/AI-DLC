import tempfile
from pathlib import Path

import pytest

from app.core.config import settings

settings.mock_mode = True
# Keep test runs out of the real run journal; must be set before app.store is imported.
_test_data = Path(tempfile.mkdtemp(prefix="ai-dlc-tests-"))
settings.run_db_path = str(_test_data / "runs.sqlite3")
settings.workflow_db_path = str(_test_data / "checkpoints.sqlite3")
settings.workspace_root = str(_test_data / "workspaces")


@pytest.fixture(autouse=True)
def isolate_api_token(monkeypatch):
    monkeypatch.setattr(settings, "api_token", "")