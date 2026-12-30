import importlib

from .constants import PaginationEnum, RoleEnum
from .settings import settings

__all__ = ["config", "settings", "RoleEnum", "PaginationEnum"]


def __getattr__(name: str):
    # Load config lazily so importing app.core.settings/app.
    # models does not require SECRET_KEY.
    if name == "config":
        return importlib.import_module(f"{__name__}.config")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
