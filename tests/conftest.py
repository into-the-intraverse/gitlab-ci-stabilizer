import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
sys.path[:0] = [str(ROOT), str(ROOT.parent / "ci-stabilizer" / "scripts")]

from shop_scenario import ShopScenario, create_repository  # noqa: E402


@pytest.fixture
def scenario():
    scenario = ShopScenario()
    threading.Thread(target=scenario.gitlab.server.serve_forever, daemon=True).start()
    yield scenario
    scenario.gitlab.server.shutdown()
    scenario.gitlab.server.server_close()


@pytest.fixture
def checkout(tmp_path, scenario, monkeypatch):
    path = create_repository(tmp_path)
    for name in ("GITLAB_CI", "CI_SERVER_URL", "CI_PROJECT_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITLAB_URL", scenario.gitlab.url)
    monkeypatch.setenv("GITLAB_PROJECT", "acme/shop")
    monkeypatch.setenv("CI_STABILIZER_GITLAB_TOKEN", scenario.gitlab.token)
    monkeypatch.chdir(path)
    return path
