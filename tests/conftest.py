import pytest

from app.config.settings import Settings


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests hermetic: never read the developer's local `.env` file.

    Without this, `Settings(...)` calls in tests inherit whatever sources, keys,
    and paths the local environment configures, which can change test behavior
    and even trigger real network calls.
    """
    monkeypatch.setitem(Settings.model_config, "env_file", None)
