"""The only package that reads or writes CODEX data files."""

import os
from contextvars import ContextVar, Token
from copy import deepcopy
from pathlib import Path
from typing import Any


_request_cache: ContextVar[dict[tuple[str, str], Any] | None] = ContextVar(
    "codex_storage_request_cache",
    default=None,
)


def begin_request_cache() -> Token[dict[tuple[str, str], Any] | None]:
    """Start an isolated storage-read cache for one HTTP request."""
    return _request_cache.set({})


def end_request_cache(token: Token[dict[tuple[str, str], Any] | None]) -> None:
    """Discard the request cache and restore the previous context."""
    _request_cache.reset(token)


def get_request_cache_value(namespace: str, path: str | Path) -> tuple[bool, Any]:
    """Return a defensive copy of a cached value, if this request has one."""
    cache = _request_cache.get()
    key = (namespace, os.path.normcase(os.path.abspath(os.fspath(path))))
    if cache is None or key not in cache:
        return False, None
    return True, deepcopy(cache[key])


def set_request_cache_value(
    namespace: str,
    path: str | Path,
    value: Any,
) -> None:
    """Cache a defensive copy of a storage read for this request."""
    cache = _request_cache.get()
    if cache is not None:
        key = (namespace, os.path.normcase(os.path.abspath(os.fspath(path))))
        cache[key] = deepcopy(value)


def invalidate_request_cache(path: str | Path) -> None:
    """Discard every cached representation of a file after a storage write."""
    cache = _request_cache.get()
    if cache is None:
        return
    normalized_path = os.path.normcase(os.path.abspath(os.fspath(path)))
    for key in [key for key in cache if key[1] == normalized_path]:
        del cache[key]
