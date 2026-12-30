import pytest
from pydantic import ValidationError
from sqlalchemy.engine import URL

from app.core.settings import Settings, get_settings

_DB_ENV_KEYS = (
    "DATABASE_URL",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "SECRET_KEY",
)
_VALID_SECRET_KEY = "unit-test-secret-key-with-length-32"


def _clear_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _DB_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_database_url_backward_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    raw_url = "postgresql+asyncpg://appuser:pass@localhost:5432/appdb"
    cfg = Settings(_env_file=None, DATABASE_URL=raw_url, SECRET_KEY=_VALID_SECRET_KEY)

    assert raw_url == cfg.DATABASE_URL
    resolved = cfg.database_url
    assert isinstance(resolved, URL)
    assert resolved.drivername == "postgresql+asyncpg"
    assert resolved.host == "localhost"
    assert resolved.port == 5432
    assert resolved.database == "appdb"
    assert resolved.username == "appuser"
    assert resolved.password == "pass"


def test_sqlite_database_url_compatibility(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_db_env(monkeypatch)
    raw_url = "sqlite+aiosqlite:///:memory:"
    cfg = Settings(_env_file=None, DATABASE_URL=raw_url, SECRET_KEY=_VALID_SECRET_KEY)

    assert raw_url == cfg.DATABASE_URL
    resolved = cfg.database_url
    assert isinstance(resolved, URL)
    assert resolved.drivername == "sqlite+aiosqlite"
    assert resolved.get_backend_name() == "sqlite"
    assert resolved.database == ":memory:"


def test_separate_db_settings_construct_url_with_default_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    cfg = Settings(
        _env_file=None,
        DB_HOST="rds.internal",
        DB_NAME="service_db",
        DB_USER="service_user",
        DB_PASSWORD="plain-password",
        SECRET_KEY=_VALID_SECRET_KEY,
    )

    assert cfg.DATABASE_URL is None
    assert cfg.DB_PORT == 5432
    resolved = cfg.database_url
    assert resolved.drivername == "postgresql+asyncpg"
    assert resolved.host == "rds.internal"
    assert resolved.port == 5432
    assert resolved.database == "service_db"
    assert resolved.username == "service_user"
    assert resolved.password == "plain-password"


def test_separate_db_settings_custom_port_via_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    monkeypatch.setenv("DB_HOST", "db.example.com")
    monkeypatch.setenv("DB_PORT", "5433")
    monkeypatch.setenv("DB_NAME", "prod_db")
    monkeypatch.setenv("DB_USER", "prod_user")
    monkeypatch.setenv("DB_PASSWORD", "env-password")
    monkeypatch.setenv("SECRET_KEY", _VALID_SECRET_KEY)
    get_settings.cache_clear()

    try:
        cfg = get_settings()
        resolved = cfg.database_url
        assert resolved.host == "db.example.com"
        assert resolved.port == 5433
        assert resolved.database == "prod_db"
        assert resolved.username == "prod_user"
        assert resolved.password == "env-password"
    finally:
        get_settings.cache_clear()


def test_database_url_takes_precedence_over_db_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    raw_url = "postgresql+asyncpg://primary:secret@primary-host:6432/primary_db"
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=raw_url,
        DB_HOST="ignored-host",
        DB_PORT=5432,
        DB_NAME="ignored_db",
        DB_USER="ignored_user",
        DB_PASSWORD="ignored-password",
        SECRET_KEY=_VALID_SECRET_KEY,
    )

    resolved = cfg.database_url
    assert resolved.host == "primary-host"
    assert resolved.port == 6432
    assert resolved.database == "primary_db"
    assert resolved.username == "primary"


def test_database_url_precedence_ignores_partial_db_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        DB_HOST="partial-host",
        SECRET_KEY=_VALID_SECRET_KEY,
    )

    assert cfg.database_url.drivername == "sqlite+aiosqlite"


def test_blank_database_url_falls_back_to_db_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="   ",
        DB_HOST="fallback-host",
        DB_PORT=5432,
        DB_NAME="fallback_db",
        DB_USER="fallback_user",
        DB_PASSWORD="fallback-password",
        SECRET_KEY=_VALID_SECRET_KEY,
    )

    assert cfg.DATABASE_URL is None
    assert cfg.database_url.host == "fallback-host"
    assert cfg.database_url.database == "fallback_db"


def test_special_characters_in_password_preserved_without_encoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    special_password = "p@ss%word/with:special?chars#here"
    cfg = Settings(
        _env_file=None,
        DB_HOST="rds.example.com",
        DB_PORT=5432,
        DB_NAME="app_db",
        DB_USER="app_user",
        DB_PASSWORD=special_password,
        SECRET_KEY=_VALID_SECRET_KEY,
    )

    resolved = cfg.database_url
    assert resolved.password == special_password
    assert special_password not in str(resolved)
    assert "***" in str(resolved)
    assert special_password not in repr(cfg)


def test_missing_all_database_config_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, SECRET_KEY=_VALID_SECRET_KEY)

    message = str(exc_info.value)
    assert "Incomplete database configuration" in message
    for field in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD"):
        assert field in message


@pytest.mark.parametrize(
    "missing_field",
    ["DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD"],
)
def test_incomplete_db_settings_rejected_without_leaking_password(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    missing_field: str,
) -> None:
    _clear_db_env(monkeypatch)
    sensitive_password = "UltraSecretPassword@999%"
    kwargs: dict[str, object] = {
        "DB_HOST": "rds.example.com",
        "DB_PORT": 5432,
        "DB_NAME": "app_db",
        "DB_USER": "app_user",
        "DB_PASSWORD": sensitive_password,
        "SECRET_KEY": _VALID_SECRET_KEY,
    }
    kwargs[missing_field] = ""

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, **kwargs)  # type: ignore[arg-type]

    message = str(exc_info.value)
    assert missing_field in message
    assert sensitive_password not in message
    assert sensitive_password not in caplog.text


def test_invalid_database_url_does_not_leak_credentials(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _clear_db_env(monkeypatch)
    sensitive_password = "LeakyUrlPassword@123%"
    invalid_url = f"not-a-valid-url://user:{sensitive_password}@host/db"

    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            DATABASE_URL=invalid_url,
            SECRET_KEY=_VALID_SECRET_KEY,
        )

    message = str(exc_info.value)
    assert "DATABASE_URL must be a valid SQLAlchemy database URL" in message
    assert sensitive_password not in message
    assert invalid_url not in message
    assert sensitive_password not in caplog.text


def test_invalid_secret_key_does_not_leak_db_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_db_env(monkeypatch)
    sensitive_password = "HiddenDbPassword#456"
    short_secret = "too-short"

    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            DB_HOST="rds.example.com",
            DB_NAME="app_db",
            DB_USER="app_user",
            DB_PASSWORD=sensitive_password,
            SECRET_KEY=short_secret,
        )

    message = str(exc_info.value)
    assert sensitive_password not in message
    assert short_secret not in message
