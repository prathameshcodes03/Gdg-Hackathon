"""Regression: agent entry points can reach the backend's Neon database.

The FastAPI backend keeps `DATABASE_URL` in `Backend/.env`, which the agent's
own dotenv chain (`services/agent/.env`, then repo-root `.env`) does not read.
Without the fallback an ordinary `python scripts/preflight.py` reported
`DATABASE_URL not configured` while the API connected fine.

These tests use temporary dotenv files only; they never read the real `.env`
files and never connect to a database.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent import config as config_module
from agent.config import Settings

AGENT_DB = "postgresql+psycopg://agent:secret@agent-host/agentdb"
ROOT_DB = "postgresql+psycopg://root:secret@root-host/rootdb"
BACKEND_DB = "postgresql+psycopg://backend:secret@backend-host/backenddb"
BACKEND_DIRECT_DB = "postgresql://backend:secret@backend-host-direct/backenddb"


def _write_env(path: Path, values: dict[str, str]) -> None:
    lines = [f"{key}={value}\n" for key, value in values.items()]
    path.write_text("".join(lines), encoding="utf-8")


@pytest.fixture
def dotenv_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolate the agent dotenv chain and the backend fallback in tmp_path."""
    # Process environment must not mask what the dotenv files provide.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DIRECT_DATABASE_URL", raising=False)

    backend_dir = tmp_path / "Backend"
    backend_dir.mkdir()
    monkeypatch.setattr(config_module, "_BACKEND_DIR", backend_dir)

    agent_env = tmp_path / "agent.env"
    root_env = tmp_path / "root.env"
    agent_env.write_text("", encoding="utf-8")
    root_env.write_text("", encoding="utf-8")
    return agent_env, root_env, backend_dir / ".env"


def _settings(agent_env: Path, root_env: Path) -> Settings:
    # `_env_file` replaces the model's canonical paths for this instance only.
    return Settings(_env_file=(str(agent_env), str(root_env)))


def test_agent_database_urls_fall_back_to_backend_dotenv(dotenv_files) -> None:
    agent_env, root_env, backend_env = dotenv_files
    _write_env(
        backend_env,
        {
            "DATABASE_URL": BACKEND_DB,
            "DIRECT_DATABASE_URL": BACKEND_DIRECT_DB,
            # An unrelated backend secret that must not reach agent settings.
            "JWT_SECRET_KEY": "backend-only-secret",
        },
    )

    settings = _settings(agent_env, root_env)

    assert settings.database_url == BACKEND_DB
    assert settings.direct_database_url == BACKEND_DIRECT_DB
    assert settings.metrics_enabled is True
    assert not hasattr(settings, "jwt_secret_key")


def test_empty_database_url_in_agent_dotenv_still_falls_back(dotenv_files) -> None:
    agent_env, root_env, backend_env = dotenv_files
    _write_env(agent_env, {"DATABASE_URL": ""})
    _write_env(backend_env, {"DATABASE_URL": BACKEND_DB})

    settings = _settings(agent_env, root_env)

    assert settings.database_url == BACKEND_DB


def test_repo_root_dotenv_wins_over_backend_fallback(dotenv_files) -> None:
    agent_env, root_env, backend_env = dotenv_files
    _write_env(root_env, {"DATABASE_URL": ROOT_DB})
    _write_env(
        backend_env,
        {"DATABASE_URL": BACKEND_DB, "DIRECT_DATABASE_URL": BACKEND_DIRECT_DB},
    )

    settings = _settings(agent_env, root_env)

    assert settings.database_url == ROOT_DB
    # An agent-configured database URL never inherits the backend's direct DSN.
    assert settings.direct_database_url == ""


def test_process_environment_wins_over_backend_fallback(
    dotenv_files, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_env, root_env, backend_env = dotenv_files
    _write_env(backend_env, {"DATABASE_URL": BACKEND_DB})
    monkeypatch.setenv("DATABASE_URL", AGENT_DB)

    settings = _settings(agent_env, root_env)

    assert settings.database_url == AGENT_DB


def test_explicit_empty_database_url_disables_the_fallback(dotenv_files) -> None:
    agent_env, root_env, backend_env = dotenv_files
    _write_env(
        backend_env,
        {"DATABASE_URL": BACKEND_DB, "DIRECT_DATABASE_URL": BACKEND_DIRECT_DB},
    )

    settings = Settings(database_url="", _env_file=(str(agent_env), str(root_env)))

    assert settings.database_url == ""
    assert settings.direct_database_url == ""
    assert settings.metrics_enabled is False
