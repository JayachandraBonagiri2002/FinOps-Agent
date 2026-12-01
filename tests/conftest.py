"""Shared test setup: dummy env so modules import offline, temp database."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Set BEFORE any project import — llm_client builds its OpenAI client at import
os.environ.setdefault("AZURE_OPENAI_ENDPOINT", "https://test.invalid")
os.environ.setdefault("AZURE_OPENAI_API_KEY", "test-key")
os.environ.setdefault("AZURE_OPENAI_API_VERSION", "2024-08-01-preview")
os.environ.setdefault("AZURE_SUBSCRIPTION_ID", "test")

import pytest  # noqa: E402


@pytest.fixture()
def tmp_store(tmp_path, monkeypatch):
    """Point utils.store at a fresh temp database for the test."""
    from utils import store
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "test_finops.db"))
    store.init_db()
    return store


@pytest.fixture()
def demo_mode(monkeypatch):
    """Force the demo executor path (never touch Azure in tests)."""
    from tools import executor
    monkeypatch.setattr(executor, "LIVE_MODE", False)
    return executor
