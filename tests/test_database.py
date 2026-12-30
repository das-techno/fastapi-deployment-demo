from typing import Any

import pytest
from sqlalchemy.engine import URL

import app.db.database as db_module
from app.core.settings import get_settings

_ENV_KEYS = (
    "DATABASE_URL",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "DB_SSL",
    "DB_ECHO",
    "DB_POOL_SIZE",
    "DB_MAX_OVERFLOW",
    "DB_POOL_PRE_PING",
    "SECRET_KEY",
)
_VALID_SECRET_KEY = "unit-test-secret-key-with-length-32"


def _clear_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SECRET_KEY", _VALID_SECRET_KEY)
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _reset_settings_cache() -> Any:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def test_sqlite_engine_creation_and_pool_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("DB_ECHO", "true")
    monkeypatch.setenv("DB_POOL_PRE_PING", "false")

    captured: dict[str, Any] = {}
    real_create_async_engine = db_module.create_async_engine

    def _spy(url: Any, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return real_create_async_engine(url, **kwargs)

    monkeypatch.setattr(db_module, "create_async_engine", _spy)

    engine = db_module.create_engine_from_settings()
    try:
        assert isinstance(captured["url"], URL)
        assert captured["url"].get_backend_name() == "sqlite"
        assert captured["url"].drivername == "sqlite+aiosqlite"
        assert captured["kwargs"] == {"echo": True, "pool_pre_ping": False}
        assert "pool_size" not in captured["kwargs"]
        assert "max_overflow" not in captured["kwargs"]
        assert "connect_args" not in captured["kwargs"]
    finally:
        await engine.dispose()


async def test_sqlite_never_receives_ssl_connect_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("DB_SSL", "true")

    captured: dict[str, Any] = {}
    real_create_async_engine = db_module.create_async_engine

    def _spy(url: Any, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return real_create_async_engine(url, **kwargs)

    monkeypatch.setattr(db_module, "create_async_engine", _spy)

    engine = db_module.create_engine_from_settings()
    try:
        assert captured["url"].get_backend_name() == "sqlite"
        assert "connect_args" not in captured["kwargs"]
        assert "pool_size" not in captured["kwargs"]
        assert "max_overflow" not in captured["kwargs"]
    finally:
        await engine.dispose()


async def test_postgres_split_env_engine_pool_and_ssl_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    raw_password = "p@ss%word/with:special?chars#here"
    monkeypatch.setenv("DB_HOST", "rds.example.com")
    monkeypatch.setenv("DB_PORT", "5433")
    monkeypatch.setenv("DB_NAME", "service_db")
    monkeypatch.setenv("DB_USER", "service_user")
    monkeypatch.setenv("DB_PASSWORD", raw_password)
    monkeypatch.setenv("DB_POOL_SIZE", "7")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "14")
    monkeypatch.setenv("DB_ECHO", "false")
    monkeypatch.setenv("DB_POOL_PRE_PING", "true")

    captured: dict[str, Any] = {}
    real_create_async_engine = db_module.create_async_engine

    def _spy(url: Any, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return real_create_async_engine(url, **kwargs)

    monkeypatch.setattr(db_module, "create_async_engine", _spy)

    engine = db_module.create_engine_from_settings()
    try:
        url = captured["url"]
        assert isinstance(url, URL)
        assert url.drivername == "postgresql+asyncpg"
        assert url.host == "rds.example.com"
        assert url.port == 5433
        assert url.database == "service_db"
        assert url.username == "service_user"
        assert url.password == raw_password
        assert captured["kwargs"] == {
            "echo": False,
            "pool_pre_ping": True,
            "pool_size": 7,
            "max_overflow": 14,
        }
        assert "connect_args" not in captured["kwargs"]
        assert engine.pool.size() == 7  # type: ignore[attr-defined]
        assert engine.pool._max_overflow == 14  # type: ignore[attr-defined]
    finally:
        await engine.dispose()


async def test_postgres_ssl_enabled_passes_connect_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv("DB_HOST", "rds.example.com")
    monkeypatch.setenv("DB_NAME", "service_db")
    monkeypatch.setenv("DB_USER", "service_user")
    monkeypatch.setenv("DB_PASSWORD", "secret-pass")
    monkeypatch.setenv("DB_SSL", "true")

    captured: dict[str, Any] = {}
    real_create_async_engine = db_module.create_async_engine

    def _spy(url: Any, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return real_create_async_engine(url, **kwargs)

    monkeypatch.setattr(db_module, "create_async_engine", _spy)

    engine = db_module.create_engine_from_settings()
    try:
        assert captured["url"].drivername == "postgresql+asyncpg"
        assert captured["kwargs"]["connect_args"] == {"ssl": True}
        assert captured["kwargs"]["pool_size"] == 5
        assert captured["kwargs"]["max_overflow"] == 10
    finally:
        await engine.dispose()


async def test_engine_creation_does_not_expose_credentials_in_logs_or_repr(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _clear_db_env(monkeypatch)
    sensitive_password = "SuperSecretRdsPassword@2026%"
    monkeypatch.setenv("DB_HOST", "rds.example.com")
    monkeypatch.setenv("DB_NAME", "service_db")
    monkeypatch.setenv("DB_USER", "service_user")
    monkeypatch.setenv("DB_PASSWORD", sensitive_password)
    monkeypatch.setenv("DB_SSL", "true")

    engine = db_module.create_engine_from_settings()
    try:
        assert sensitive_password not in repr(engine)
        assert sensitive_password not in str(engine.url)
        assert sensitive_password not in caplog.text
    finally:
        await engine.dispose()
