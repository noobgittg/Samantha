"""Ultra-fast multi-layer caching & shared HTTP session pool for REPO-V2."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import re
import time
from collections import OrderedDict
from email.utils import formatdate
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple

try:
    import aiohttp
except ImportError:  # pragma: no cover
    aiohttp = None  # type: ignore

try:
    from cachetools import TTLCache
except ImportError:  # pragma: no cover
    class TTLCache(OrderedDict):  # type: ignore
        """Minimal TTL-evicting OrderedDict fallback when cachetools is absent."""

        def __init__(self, maxsize: int = 1024, ttl: float = 300.0):
            super().__init__()
            self.maxsize = max(1, int(maxsize))
            self.ttl = float(ttl)

        def _purge(self) -> None:
            now = time.monotonic()
            expired = [k for k, (_, exp) in self.items() if exp <= now]
            for k in expired:
                super().__delitem__(k)

        def __contains__(self, key: object) -> bool:
            if not super().__contains__(key):
                return False
            _, exp = super().__getitem__(key)
            if exp <= time.monotonic():
                super().__delitem__(key)
                return False
            return True

        def __getitem__(self, key: Any) -> Any:
            val, exp = super().__getitem__(key)
            if exp <= time.monotonic():
                super().__delitem__(key)
                raise KeyError(key)
            self.move_to_end(key)
            return val

        def __setitem__(self, key: Any, value: Any) -> None:
            self._purge()
            if key in self:
                super().__delitem__(key)
            elif len(self) >= self.maxsize:
                self.popitem(last=False)
            super().__setitem__(key, (value, time.monotonic() + self.ttl))

        def get(self, key: Any, default: Any = None) -> Any:
            try:
                return self[key]
            except KeyError:
                return default

        def pop(self, key: Any, *args: Any) -> Any:
            try:
                val, exp = super().pop(key)
                if exp <= time.monotonic():
                    raise KeyError(key)
                return val
            except KeyError:
                if args:
                    return args[0]
                raise

from info import ADMINS, CACHE_TIME, OWNER_ID

logger = logging.getLogger(__name__)

_MISS = object()

# ---------------------------------------------------------------------------
# Multi-layer TTL caches
# ---------------------------------------------------------------------------
_DEFAULT_TTL = max(30, int(CACHE_TIME or 300))

admin_settings_cache: TTLCache = TTLCache(maxsize=64, ttl=300)
group_settings_cache: TTLCache = TTLCache(maxsize=2048, ttl=300)
owner_admins_cache: TTLCache = TTLCache(maxsize=32, ttl=300)
file_meta_cache: TTLCache = TTLCache(maxsize=10000, ttl=600)
search_cache: TTLCache = TTLCache(maxsize=4096, ttl=_DEFAULT_TTL)
imdb_cache: TTLCache = TTLCache(maxsize=2048, ttl=3600)
filter_cache: TTLCache = TTLCache(maxsize=4096, ttl=300)
gfilter_cache: TTLCache = TTLCache(maxsize=2048, ttl=300)
connection_cache: TTLCache = TTLCache(maxsize=4096, ttl=300)
user_chat_cache: TTLCache = TTLCache(maxsize=8192, ttl=300)
html_page_cache: TTLCache = TTLCache(maxsize=1024, ttl=300)
db_stats_cache: TTLCache = TTLCache(maxsize=16, ttl=60)
broadcast_cache: TTLCache = TTLCache(maxsize=256, ttl=60)

_ALL_CACHES: Dict[str, TTLCache] = {
    "admin_settings": admin_settings_cache,
    "group_settings": group_settings_cache,
    "owner_admins": owner_admins_cache,
    "file_meta": file_meta_cache,
    "search": search_cache,
    "imdb": imdb_cache,
    "filter": filter_cache,
    "gfilter": gfilter_cache,
    "connection": connection_cache,
    "user_chat": user_chat_cache,
    "html_page": html_page_cache,
    "db_stats": db_stats_cache,
    "broadcast": broadcast_cache,
}

_cache_metrics: Dict[str, Dict[str, int]] = {
    name: {"hits": 0, "misses": 0, "invalidations": 0}
    for name in _ALL_CACHES
}


def _record_hit(layer: str) -> None:
    m = _cache_metrics.get(layer)
    if m is not None:
        m["hits"] += 1


def _record_miss(layer: str) -> None:
    m = _cache_metrics.get(layer)
    if m is not None:
        m["misses"] += 1


def _record_invalidation(layer: str) -> None:
    m = _cache_metrics.get(layer)
    if m is not None:
        m["invalidations"] += 1


def cache_get(cache_obj: TTLCache, key: Any, layer: str) -> Any:
    val = cache_obj.get(key, _MISS)
    if val is _MISS:
        _record_miss(layer)
        return _MISS
    _record_hit(layer)
    return val


def cache_set(cache_obj: TTLCache, key: Any, value: Any) -> Any:
    cache_obj[key] = value
    return value


# ---------------------------------------------------------------------------
# Pure LRU-cached helpers
# ---------------------------------------------------------------------------
@lru_cache(maxsize=4096)
def build_search_pattern(query: str) -> str:
    q = (query or "").strip()
    if not q:
        return "."
    if " " not in q:
        return r"(\b|[\.\+\-_])" + re.escape(q) + r"(\b|[\.\+\-_])"
    return re.escape(q).replace(r"\ ", r".*[\s\.\+\-_()]")


@lru_cache(maxsize=4096)
def compile_search_regex(raw_pattern: str) -> Optional[re.Pattern]:
    try:
        return re.compile(raw_pattern, flags=re.IGNORECASE)
    except re.error:
        return None


@lru_cache(maxsize=4096)
def format_file_size(size: float) -> str:
    units = ("Bytes", "KB", "MB", "GB", "TB", "PB", "EB")
    val = float(size or 0)
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        idx += 1
        val /= 1024.0
    return f"{val:.2f} {units[idx]}"


@lru_cache(maxsize=1024)
def is_admin_user_cached(user_id: int, owner_id: int, admins_tuple: Tuple[Any, ...]) -> bool:
    if owner_id and user_id == owner_id:
        return True
    return user_id in admins_tuple or str(user_id) in admins_tuple


@lru_cache(maxsize=2048)
def compute_etag(content_bytes: bytes) -> str:
    digest = hashlib.blake2b(content_bytes, digest_size=16).hexdigest()
    return f'"{digest}"'


@lru_cache(maxsize=1024)
def guess_mime_type(file_name: str, fallback: str = "application/octet-stream") -> str:
    if not file_name:
        return fallback
    guessed, _ = mimetypes.guess_type(file_name)
    return guessed or fallback


# ---------------------------------------------------------------------------
# Typed layer accessors & instant invalidation
# ---------------------------------------------------------------------------
def is_miss(value: Any) -> bool:
    return value is _MISS


def get_cached_admin_settings(key: str = "global") -> Any:
    return cache_get(admin_settings_cache, key, "admin_settings")


def set_cached_admin_settings(value: Dict[str, Any], key: str = "global") -> Dict[str, Any]:
    return cache_set(admin_settings_cache, key, value)


def get_cached_owner_admins() -> Tuple[int, Tuple[Any, ...]]:
    cached = cache_get(owner_admins_cache, "principals", "owner_admins")
    if cached is not _MISS:
        return cached
    admin_cfg = admin_settings_cache.get("global")
    extra_admins = ()
    dyn_owner = OWNER_ID
    if isinstance(admin_cfg, dict):
        if admin_cfg.get("owner_id"):
            try:
                dyn_owner = int(admin_cfg["owner_id"])
            except (TypeError, ValueError):
                pass
        if isinstance(admin_cfg.get("admins"), (list, tuple, set)):
            extra_admins = tuple(admin_cfg["admins"])
    merged = tuple(dict.fromkeys([*(ADMINS or []), *extra_admins, *([dyn_owner] if dyn_owner else [])]))
    result = (int(dyn_owner or 0), merged)
    return cache_set(owner_admins_cache, "principals", result)


def is_owner_or_admin(user_id: Any) -> bool:
    if user_id is None:
        return False
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    owner_id, admins_tuple = get_cached_owner_admins()
    return is_admin_user_cached(uid, owner_id, admins_tuple)


def invalidate_admin_settings() -> None:
    admin_settings_cache.clear()
    owner_admins_cache.clear()
    is_admin_user_cached.cache_clear()
    _record_invalidation("admin_settings")
    _record_invalidation("owner_admins")


def get_cached_group_settings(group_id: Any) -> Any:
    return cache_get(group_settings_cache, str(group_id), "group_settings")


def set_cached_group_settings(group_id: Any, settings: Dict[str, Any]) -> Dict[str, Any]:
    return cache_set(group_settings_cache, str(group_id), settings)


def invalidate_group_settings(group_id: Any = None) -> None:
    if group_id is None:
        group_settings_cache.clear()
    else:
        group_settings_cache.pop(str(group_id), None)
    _record_invalidation("group_settings")


def get_cached_file_meta(file_id: str) -> Any:
    return cache_get(file_meta_cache, file_id, "file_meta")


def set_cached_file_meta(file_id: str, details: Any) -> Any:
    return cache_set(file_meta_cache, file_id, details)


def get_cached_search(cache_key: str) -> Any:
    return cache_get(search_cache, cache_key, "search")


def set_cached_search(cache_key: str, result: Any) -> Any:
    return cache_set(search_cache, cache_key, result)


def invalidate_search_cache() -> None:
    search_cache.clear()
    _record_invalidation("search")


def invalidate_file_cache(file_id: Optional[str] = None) -> None:
    if file_id:
        file_meta_cache.pop(file_id, None)
        html_page_cache.pop(f"watch:{file_id}", None)
        html_page_cache.pop(f"dl:{file_id}", None)
    else:
        file_meta_cache.clear()
        html_page_cache.clear()
    search_cache.clear()
    db_stats_cache.clear()
    _record_invalidation("file_meta")
    _record_invalidation("search")
    _record_invalidation("html_page")
    _record_invalidation("db_stats")


def get_cached_imdb(cache_key: str) -> Any:
    return cache_get(imdb_cache, cache_key, "imdb")


def set_cached_imdb(cache_key: str, data: Any) -> Any:
    return cache_set(imdb_cache, cache_key, data)


def invalidate_imdb_cache() -> None:
    imdb_cache.clear()
    _record_invalidation("imdb")


def get_cached_filter(cache_key: str) -> Any:
    return cache_get(filter_cache, cache_key, "filter")


def set_cached_filter(cache_key: str, data: Any) -> Any:
    return cache_set(filter_cache, cache_key, data)


def invalidate_filter_cache(group_id: Any = None) -> None:
    if group_id is None:
        filter_cache.clear()
    else:
        prefix = f"{group_id}:"
        for k in [k for k in list(filter_cache.keys()) if str(k).startswith(prefix)]:
            filter_cache.pop(k, None)
    _record_invalidation("filter")


def get_cached_gfilter(cache_key: str) -> Any:
    return cache_get(gfilter_cache, cache_key, "gfilter")


def set_cached_gfilter(cache_key: str, data: Any) -> Any:
    return cache_set(gfilter_cache, cache_key, data)


def invalidate_gfilter_cache() -> None:
    gfilter_cache.clear()
    _record_invalidation("gfilter")


def get_cached_connection(cache_key: str) -> Any:
    return cache_get(connection_cache, cache_key, "connection")


def set_cached_connection(cache_key: str, data: Any) -> Any:
    return cache_set(connection_cache, cache_key, data)


def invalidate_connection_cache(user_id: Any = None) -> None:
    if user_id is None:
        connection_cache.clear()
    else:
        prefix = f"{user_id}:"
        for k in [k for k in list(connection_cache.keys()) if str(k).startswith(prefix)]:
            connection_cache.pop(k, None)
    _record_invalidation("connection")


def get_cached_user_chat(cache_key: str) -> Any:
    return cache_get(user_chat_cache, cache_key, "user_chat")


def set_cached_user_chat(cache_key: str, data: Any) -> Any:
    return cache_set(user_chat_cache, cache_key, data)


def invalidate_user_cache(user_id: Any = None) -> None:
    if user_id is None:
        user_chat_cache.clear()
    else:
        uid = str(user_id)
        for prefix in ("user_exists:", "ban:", "verify:"):
            user_chat_cache.pop(f"{prefix}{uid}", None)
        user_chat_cache.pop("banned_all", None)
    _record_invalidation("user_chat")


def invalidate_chat_cache(chat_id: Any = None) -> None:
    if chat_id is None:
        user_chat_cache.clear()
    else:
        cid = str(chat_id)
        user_chat_cache.pop(f"chat:{cid}", None)
        user_chat_cache.pop("banned_all", None)
    _record_invalidation("user_chat")


def get_cached_html(key: str) -> Optional[Tuple[bytes, str, str, int]]:
    res = cache_get(html_page_cache, key, "html_page")
    return None if res is _MISS else res


def set_cached_html(
    key: str,
    body: bytes,
    etag: Optional[str] = None,
    last_modified_ts: Optional[int] = None,
) -> Tuple[bytes, str, str, int]:
    ts = int(last_modified_ts if last_modified_ts is not None else time.time())
    tag = etag or compute_etag(body)
    lm_str = formatdate(ts, usegmt=True)
    entry = (body, tag, lm_str, ts)
    return cache_set(html_page_cache, key, entry)


def invalidate_html_cache(key: Optional[str] = None) -> None:
    if key is None:
        html_page_cache.clear()
    else:
        html_page_cache.pop(key, None)
    _record_invalidation("html_page")


def invalidate_all_caches() -> None:
    for name, c in _ALL_CACHES.items():
        c.clear()
        _record_invalidation(name)
    is_admin_user_cached.cache_clear()
    build_search_pattern.cache_clear()
    compile_search_regex.cache_clear()
    format_file_size.cache_clear()
    compute_etag.cache_clear()
    guess_mime_type.cache_clear()


def get_cache_stats() -> Dict[str, Any]:
    return {
        name: {
            "size": len(cache_obj),
            "maxsize": getattr(cache_obj, "maxsize", None),
            "ttl": getattr(cache_obj, "ttl", None),
            **_cache_metrics[name],
        }
        for name, cache_obj in _ALL_CACHES.items()
    }


# ---------------------------------------------------------------------------
# Shared singleton aiohttp.ClientSession with pooled TCPConnector
# ---------------------------------------------------------------------------
_http_session: Optional[Any] = None
_http_session_loop: Optional[asyncio.AbstractEventLoop] = None
_http_lock: Optional[asyncio.Lock] = None
_http_lock_loop: Optional[asyncio.AbstractEventLoop] = None


async def get_http_session() -> "aiohttp.ClientSession":
    global _http_session, _http_session_loop, _http_lock, _http_lock_loop
    if aiohttp is None:  # pragma: no cover
        raise RuntimeError("aiohttp is required for HTTP operations")

    loop = asyncio.get_running_loop()
    if (
        _http_session is not None
        and not _http_session.closed
        and _http_session_loop is loop
    ):
        return _http_session

    if _http_lock is None or _http_lock_loop is not loop:
        _http_lock = asyncio.Lock()
        _http_lock_loop = loop

    async with _http_lock:
        if (
            _http_session is None
            or _http_session.closed
            or _http_session_loop is not loop
        ):
            if _http_session is not None and not _http_session.closed:
                try:
                    await _http_session.close()
                except Exception:
                    pass
            connector = aiohttp.TCPConnector(
                limit=50,
                ttl_dns_cache=300,
                enable_cleanup_closed=True,
            )
            timeout = aiohttp.ClientTimeout(total=15, connect=5, sock_read=10)
            _http_session = aiohttp.ClientSession(
                connector=connector,
                timeout=timeout,
            )
            _http_session_loop = loop
    return _http_session


async def close_http_session() -> None:
    global _http_session, _http_session_loop
    if _http_session is not None and not _http_session.closed:
        try:
            await _http_session.close()
        except Exception as exc:
            logger.warning("Error closing shared HTTP session: %s", exc)
    _http_session = None
    _http_session_loop = None
