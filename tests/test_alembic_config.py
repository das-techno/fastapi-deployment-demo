import importlib.util
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import alembic.context as alembic_context
import pytest
from pydantic import ValidationError
from sqlalchemy import pool
from sqlalchemy.engine import URL

_ALEMBIC_ENV_PATH = Path(__file__).resolve().parent.parent / "alembic" / "env.py"
_DB_ENV_KEYS = (
    "DATABASE_URL",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "DB_SSL",
    "SECRET_KEY",
)


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _DB_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _load_alembic_env(
    monkeypatch: pytest.MonkeyPatch,
    *,
    offline: bool = True,
    configured: dict[str, Any] | None = None,
) -> Any:
    """Load alembic/env.py with a lightweight mocked Alembic context."""
    fake_config = SimpleNamespace(config_file_name=None)
    tx_state = {"entered": False, "migrated": False}

    def _configure(**kwargs: Any) -> None:
        if configured is not None:
            configured.update(kwargs)

    def _begin_transaction():
        tx_state["entered"] = True
        return nullcontext()

    def _run_migrations() -> None:
        tx_state["migrated"] = True

    monkeypatch.setattr(alembic_context, "config", fake_config, raising=False)
    monkeypatch.setattr(alembic_context, "is_offline_mode", lambda: offline)
    monkeypatch.setattr(alembic_context, "configure", _configure)
    monkeypatch.setattr(alembic_context, "begin_transaction", _begin_transaction)
    monkeypatch.setattr(alembic_context, "run_migrations", _run_migrations)

    spec = importlib.util.spec_from_file_location("alembic_env_test", _ALEMBIC_ENV_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._tx_state = tx_state  # type: ignore[attr-defined]
    return module


def test_alembic_imports_and_loads_db_config_without_secret_key() -> None:
    """Fresh Python process must load models and Alembic config without SECRET_KEY."""
    env = {k: v for k, v in os.environ.items() if k not in _DB_ENV_KEYS}
    env.update(
        {
            "DB_HOST": "rds.example.com",
            "DB_PORT": "5432",
            "DB_NAME": "app_db",
            "DB_USER": "app_user",
            "DB_PASSWORD": "p@ss%word/1:2?3#4",
        }
    )
    script = (
        "import app.models; "
        "from app.core.settings import DatabaseSettings; "
        "cfg = DatabaseSettings(); "
        "assert cfg.database_url.host == 'rds.example.com'; "
        "assert cfg.database_url.password == 'p@ss%word/1:2?3#4'"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_alembic_offline_database_url_hides_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_env(monkeypatch)
    sensitive_password = "OfflineSecret@123%"
    encoded_password = sensitive_password.replace("%", "%25").replace("@", "%40")
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql+asyncpg://appuser:{encoded_password}@localhost:5432/appdb",
    )

    configured: dict[str, Any] = {}
    env_mod = _load_alembic_env(monkeypatch, offline=True, configured=configured)

    assert env_mod._tx_state["entered"] is True
    assert env_mod._tx_state["migrated"] is True
    assert configured["url"] == "postgresql+asyncpg://appuser:***@localhost:5432/appdb"
    assert sensitive_password not in configured["url"]


def test_alembic_split_db_settings_with_percent_and_special_chars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_env(monkeypatch)
    special_password = "p@ss%word/with:special?chars#here"
    monkeypatch.setenv("DB_HOST", "rds.internal")
    monkeypatch.setenv("DB_PORT", "5433")
    monkeypatch.setenv("DB_NAME", "service_db")
    monkeypatch.setenv("DB_USER", "service_user")
    monkeypatch.setenv("DB_PASSWORD", special_password)

    configured: dict[str, Any] = {}
    env_mod = _load_alembic_env(monkeypatch, offline=True, configured=configured)
    db_url, engine_kwargs = env_mod.get_migration_db_config()

    assert isinstance(db_url, URL)
    assert db_url.drivername == "postgresql+asyncpg"
    assert db_url.host == "rds.internal"
    assert db_url.port == 5433
    assert db_url.database == "service_db"
    assert db_url.username == "service_user"
    assert db_url.password == special_password
    assert engine_kwargs == {"poolclass": pool.NullPool}
    assert special_password not in configured["url"]
    assert "***" in configured["url"]


async def test_alembic_online_uses_nullpool_and_respects_db_ssl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_env(monkeypatch)
    special_password = "OnlineSecret%word@42"
    monkeypatch.setenv("DB_HOST", "rds.internal")
    monkeypatch.setenv("DB_NAME", "service_db")
    monkeypatch.setenv("DB_USER", "service_user")
    monkeypatch.setenv("DB_PASSWORD", special_password)
    monkeypatch.setenv("DB_SSL", "true")

    env_mod = _load_alembic_env(monkeypatch, offline=True)
    captured: dict[str, Any] = {}

    class _FakeConnection:
        async def run_sync(self, fn: Any) -> None:
            fn(self)

    class _FakeConnectCtx:
        async def __aenter__(self) -> _FakeConnection:
            return _FakeConnection()

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _FakeEngine:
        def connect(self) -> _FakeConnectCtx:
            return _FakeConnectCtx()

        async def dispose(self) -> None:
            captured["disposed"] = True

    def _fake_create_async_engine(url: Any, **kwargs: Any) -> _FakeEngine:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return _FakeEngine()

    monkeypatch.setattr(env_mod, "create_async_engine", _fake_create_async_engine)
    env_mod._tx_state["entered"] = False
    env_mod._tx_state["migrated"] = False

    await env_mod.run_migrations_online()

    assert isinstance(captured["url"], URL)
    assert captured["url"].password == special_password
    assert captured["kwargs"] == {
        "poolclass": pool.NullPool,
        "connect_args": {"ssl": True},
    }
    assert captured["disposed"] is True
    assert env_mod._tx_state["entered"] is True
    assert env_mod._tx_state["migrated"] is True


def test_alembic_sqlite_ignores_db_ssl(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("DB_SSL", "true")

    env_mod = _load_alembic_env(monkeypatch, offline=True)
    db_url, engine_kwargs = env_mod.get_migration_db_config()

    assert db_url.get_backend_name() == "sqlite"
    assert engine_kwargs == {"poolclass": pool.NullPool}
    assert "connect_args" not in engine_kwargs


def test_alembic_incomplete_config_does_not_leak_credentials(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _clear_env(monkeypatch)
    sensitive_password = "LeakyMigrationPassword%999@"
    monkeypatch.setenv("DB_HOST", "rds.internal")
    monkeypatch.setenv("DB_PASSWORD", sensitive_password)

    with pytest.raises(ValidationError) as exc_info:
        _load_alembic_env(monkeypatch, offline=True)

    message = str(exc_info.value)
    assert "Incomplete database configuration" in message
    assert sensitive_password not in message
    assert sensitive_password not in caplog.text
