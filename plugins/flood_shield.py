import asyncio
import contextvars
import email.utils
import inspect
import json
import logging
import math
import time
import urllib.parse
import weakref
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional, Sequence, Tuple, Type, TypeVar

try:
    import aiohttp
except ImportError:  # pragma: no cover - test/minimal env fallback
    aiohttp = None  # type: ignore

try:
    from cachetools import TTLCache
except ImportError:  # pragma: no cover - test/minimal env fallback
    class TTLCache(dict):  # type: ignore
        """Minimal bounded TTLCache fallback when cachetools is unavailable."""

        def __init__(self, maxsize: int = 1024, ttl: float = 300.0):
            super().__init__()
            self._maxsize = max(1, int(maxsize))
            self._ttl = float(ttl)
            self._expiries: Dict[Any, float] = {}

        def _purge(self) -> None:
            now = time.monotonic()
            expired = [k for k, exp in self._expiries.items() if exp <= now]
            for k in expired:
                self._expiries.pop(k, None)
                super().pop(k, None)

        def __contains__(self, key: object) -> bool:
            self._purge()
            return super().__contains__(key)

        def __getitem__(self, key: Any) -> Any:
            self._purge()
            return super().__getitem__(key)

        def get(self, key: Any, default: Any = None) -> Any:
            self._purge()
            return super().get(key, default)

        def __setitem__(self, key: Any, value: Any) -> None:
            self._purge()
            while len(self) >= self._maxsize and key not in self:
                oldest = next(iter(self))
                self._expiries.pop(oldest, None)
                super().pop(oldest, None)
            super().__setitem__(key, value)
            self._expiries[key] = time.monotonic() + self._ttl

        def pop(self, key: Any, *args: Any) -> Any:
            self._expiries.pop(key, None)
            return super().pop(key, *args)

        def clear(self) -> None:
            self._expiries.clear()
            super().clear()

try:
    from pyrogram.errors import (
        ChannelInvalid,
        ChannelPrivate,
        ChatAdminRequired,
        ChatWriteForbidden,
        FloodWait,
        InputUserDeactivated,
        MessageDeleteForbidden,
        MessageIdInvalid,
        MessageNotModified,
        PeerIdInvalid,
        QueryIdInvalid,
        RPCError,
        UserIsBlocked,
        UserNotParticipant,
        UsernameInvalid,
        UsernameNotModified,
    )
    from pyrogram.errors.exceptions.bad_request_400 import (
        MediaEmpty,
        MessageTooLong,
        PhotoInvalidDimensions,
        WebpageMediaEmpty,
    )
except ImportError:  # pragma: no cover - test/minimal env fallback
    class RPCError(Exception):
        pass

    class FloodWait(RPCError):
        def __init__(self, value: int = 0):
            self.value = value
            super().__init__(f"FloodWait({value})")

    class MessageNotModified(RPCError):
        pass

    class QueryIdInvalid(RPCError):
        pass

    class UserIsBlocked(RPCError):
        pass

    class PeerIdInvalid(RPCError):
        pass

    class InputUserDeactivated(RPCError):
        pass

    class UserNotParticipant(RPCError):
        pass

    class ChatAdminRequired(RPCError):
        pass

    class ChatWriteForbidden(RPCError):
        pass

    class ChannelPrivate(RPCError):
        pass

    class ChannelInvalid(RPCError):
        pass

    class UsernameInvalid(RPCError):
        pass

    class UsernameNotModified(RPCError):
        pass

    class MessageDeleteForbidden(RPCError):
        pass

    class MessageIdInvalid(RPCError):
        pass

    class MediaEmpty(RPCError):
        pass

    class PhotoInvalidDimensions(RPCError):
        pass

    class WebpageMediaEmpty(RPCError):
        pass

    class MessageTooLong(RPCError):
        pass


logger = logging.getLogger("flood_shield")

T = TypeVar("T")

# ---------------------------------------------------------------------------
# Tunable Guardrails
# ---------------------------------------------------------------------------
SHORT_WAIT_THRESHOLD = 20          # <= 20s: retry AT MOST ONCE; > 20s: abort & open breaker
SHORT_WAIT_BUFFER_S = 0.25
DEFAULT_PROGRESS_EDIT_INTERVAL = 2.0
DEFAULT_HTTP_TIMEOUT_S = 10.0
DEFAULT_HTTP_CACHE_TTL_S = 300.0

DEFAULT_GLOBAL_CONCURRENCY = 20
DEFAULT_GLOBAL_RATE = 24.0         # req/sec across all chats
DEFAULT_GLOBAL_BURST = 28.0
DEFAULT_GROUP_RATE = 0.4           # ~24 msgs/min sustained per group
DEFAULT_GROUP_BURST = 5.0
DEFAULT_PM_RATE = 1.5              # ~1.5 msgs/sec sustained per PM
DEFAULT_PM_BURST = 5.0

LOG_DIGEST_INTERVAL_S = 60.0       # minimum seconds between LOG_CHANNEL alerts
STORM_ESCALATION_WINDOW_S = 30.0
STORM_ESCALATION_CHAT_COUNT = 3    # >= 3 distinct chats tripping >20s in 30s -> global breaker


class _ShieldSentinel:
    """Clean falsy sentinel representing a short-circuited / degraded guard response."""

    def __init__(self, name: str):
        self.name = name

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return f"<{self.name}>"


SHIELD_ABORTED = _ShieldSentinel("SHIELD_ABORTED")


@dataclass(frozen=True)
class ShieldOutcome:
    ok: bool
    value: Any = None
    reason: str = "ok"
    wait_s: int = 0
    error: Optional[BaseException] = None


_LAST_OUTCOME: contextvars.ContextVar[Optional[ShieldOutcome]] = contextvars.ContextVar(
    "flood_shield_last_outcome", default=None
)


def last_tg_outcome() -> Optional[ShieldOutcome]:
    """Return the most recent tg_call outcome for the current async task."""
    return _LAST_OUTCOME.get()


class TokenBucket:
    """Non-starving token bucket with capped wait so normal bursts run with 0ms delay."""

    __slots__ = ("rate", "capacity", "tokens", "updated_at")

    def __init__(self, rate: float, capacity: float):
        self.rate = max(0.01, float(rate))
        self.capacity = max(1.0, float(capacity))
        self.tokens = self.capacity
        self.updated_at = time.monotonic()

    def reserve(self, cost: float = 1.0, max_wait_s: float = 5.0) -> float:
        if cost <= 0.0:
            return 0.0
        now = time.monotonic()
        elapsed = max(0.0, now - self.updated_at)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
        self.updated_at = now
        new_tokens = self.tokens - cost
        if new_tokens >= 0.0:
            self.tokens = new_tokens
            return 0.0
        wait = min((-new_tokens) / self.rate, max_wait_s)
        self.tokens = max(new_tokens, -self.rate * max_wait_s)
        return wait


# ---------------------------------------------------------------------------
# Process-Wide Breaker, Pacing, Dedup & HTTP Caches
# ---------------------------------------------------------------------------
_global_breaker_until: float = 0.0
_chat_breakers: TTLCache = TTLCache(maxsize=8192, ttl=86400)
_http_breakers: TTLCache = TTLCache(maxsize=2048, ttl=86400)

_global_bucket = TokenBucket(DEFAULT_GLOBAL_RATE, DEFAULT_GLOBAL_BURST)
_chat_buckets: TTLCache = TTLCache(maxsize=8192, ttl=900)

_dedup_timestamps: TTLCache = TTLCache(maxsize=4096, ttl=3600)
_last_payload_hashes: TTLCache = TTLCache(maxsize=4096, ttl=3600)
_http_cache: TTLCache = TTLCache(maxsize=1024, ttl=3600)
_general_cache: TTLCache = TTLCache(maxsize=1024, ttl=3600)

_recent_long_waits: Dict[str, float] = {}

_bot_client: Any = None
_configured_log_channel: Optional[int] = None
_last_digest_sent_at: float = 0.0
_suppressed_digest_count: int = 0
_digest_reasons: Dict[str, int] = {}


class _LoopState:
    __slots__ = ("tg_semaphore", "inflight_tg", "inflight_http", "inflight_dedup", "http_session")

    def __init__(self) -> None:
        self.tg_semaphore = asyncio.Semaphore(DEFAULT_GLOBAL_CONCURRENCY)
        self.inflight_tg: Dict[str, asyncio.Future] = {}
        self.inflight_http: Dict[str, asyncio.Future] = {}
        self.inflight_dedup: Dict[str, asyncio.Future] = {}
        self.http_session: Any = None


_loop_states: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopState]" = (
    weakref.WeakKeyDictionary()
)


def _get_loop_state() -> _LoopState:
    loop = asyncio.get_running_loop()
    state = _loop_states.get(loop)
    if state is None:
        state = _LoopState()
        _loop_states[loop] = state
    return state


def make_ttl_cache(maxsize: int = 512, ttl: float = 300.0) -> TTLCache:
    return TTLCache(maxsize=maxsize, ttl=ttl)


def register_bot_client(client: Any, log_channel: Optional[int] = None) -> None:
    """Register the active Pyrogram Client and optional LOG_CHANNEL for digest alerts."""
    global _bot_client, _configured_log_channel
    if client is not None:
        _bot_client = client
    if log_channel is not None:
        try:
            _configured_log_channel = int(log_channel)
        except (TypeError, ValueError):
            _configured_log_channel = 0


def _resolve_log_channel() -> int:
    if _configured_log_channel is not None:
        return _configured_log_channel
    try:
        from info import LOG_CHANNEL
        return int(LOG_CHANNEL or 0)
    except Exception:
        return 0


def _normalize_chat_key(chat_id: Any) -> Optional[str]:
    if chat_id is None:
        return None
    return str(chat_id)


def _is_group_chat(chat_id: Any) -> bool:
    if isinstance(chat_id, int):
        return chat_id < 0
    if isinstance(chat_id, str):
        if chat_id.startswith("-"):
            return True
        if chat_id.startswith("@"):
            return True
    return False


# ---------------------------------------------------------------------------
# Circuit-Breaker Controls
# ---------------------------------------------------------------------------
def open_breaker(
    chat_id: Any = None,
    wait_s: float = 60.0,
    reason: str = "FloodWait",
    global_scope: bool = False,
) -> float:
    """Open per-chat (and optionally global) Telegram circuit breaker for `wait_s` seconds."""
    global _global_breaker_until
    duration = max(1.0, float(wait_s))
    now = time.monotonic()
    until = now + duration
    chat_key = _normalize_chat_key(chat_id)

    if global_scope or chat_key is None:
        _global_breaker_until = max(_global_breaker_until, until)
    if chat_key is not None:
        prev = float(_chat_breakers.get(chat_key, 0.0) or 0.0)
        _chat_breakers[chat_key] = max(prev, until)

        # Escalate to global breaker if >= 3 distinct chats hit long FloodWait in 30s
        _recent_long_waits[chat_key] = now
        cutoff = now - STORM_ESCALATION_WINDOW_S
        stale = [k for k, ts in _recent_long_waits.items() if ts < cutoff]
        for k in stale:
            _recent_long_waits.pop(k, None)
        if len(_recent_long_waits) >= STORM_ESCALATION_CHAT_COUNT:
            _global_breaker_until = max(_global_breaker_until, now + min(duration, 60.0))
            logger.warning(
                "⚡ FloodShield STORM ESCALATION: %d chats tripped within %.0fs — global cooldown %.0fs",
                len(_recent_long_waits),
                STORM_ESCALATION_WINDOW_S,
                min(duration, 60.0),
            )

    logger.warning(
        "🛡️ Circuit breaker OPEN [chat=%s global=%s wait=%.1fs reason=%s]",
        chat_key if chat_key is not None else "GLOBAL",
        bool(global_scope or chat_key is None),
        duration,
        reason,
    )
    return until


def breaker_remaining(chat_id: Any = None) -> float:
    """Return remaining cooldown seconds (0.0 if closed)."""
    now = time.monotonic()
    rem = max(0.0, _global_breaker_until - now)
    chat_key = _normalize_chat_key(chat_id)
    if chat_key is not None:
        chat_until = float(_chat_breakers.get(chat_key, 0.0) or 0.0)
        if chat_until > now:
            rem = max(rem, chat_until - now)
        elif chat_key in _chat_breakers:
            _chat_breakers.pop(chat_key, None)
    return rem


def is_breaker_open(chat_id: Any = None) -> bool:
    return breaker_remaining(chat_id) > 0.0


def reset_breaker(chat_id: Any = None) -> None:
    global _global_breaker_until
    if chat_id is None:
        _global_breaker_until = 0.0
        _chat_breakers.clear()
        _recent_long_waits.clear()
    else:
        chat_key = _normalize_chat_key(chat_id)
        if chat_key is not None:
            _chat_breakers.pop(chat_key, None)
            _recent_long_waits.pop(chat_key, None)


def open_http_breaker(host: str, wait_s: float = 30.0, reason: str = "HTTP 429") -> float:
    duration = max(1.0, float(wait_s))
    until = time.monotonic() + duration
    host_key = (host or "default").lower()
    prev = float(_http_breakers.get(host_key, 0.0) or 0.0)
    _http_breakers[host_key] = max(prev, until)
    logger.warning(
        "🌐 HTTP breaker OPEN [host=%s wait=%.1fs reason=%s]",
        host_key,
        duration,
        reason,
    )
    return until


def http_breaker_remaining(host: str) -> float:
    host_key = (host or "default").lower()
    until = float(_http_breakers.get(host_key, 0.0) or 0.0)
    now = time.monotonic()
    if until > now:
        return until - now
    _http_breakers.pop(host_key, None)
    return 0.0


def is_http_breaker_open(host: str) -> bool:
    return http_breaker_remaining(host) > 0.0


def reset_shield_state() -> None:
    """Reset all breakers, buckets, and caches (primarily for test isolation)."""
    global _global_breaker_until, _last_digest_sent_at, _suppressed_digest_count
    _global_breaker_until = 0.0
    _chat_breakers.clear()
    _http_breakers.clear()
    _chat_buckets.clear()
    _dedup_timestamps.clear()
    _last_payload_hashes.clear()
    _http_cache.clear()
    _general_cache.clear()
    _recent_long_waits.clear()
    _digest_reasons.clear()
    _last_digest_sent_at = 0.0
    _suppressed_digest_count = 0
    _global_bucket.tokens = _global_bucket.capacity
    _global_bucket.updated_at = time.monotonic()
    _loop_states.clear()


# ---------------------------------------------------------------------------
# LOG_CHANNEL Digest (Rate-Limited, Never Floods LOG_CHANNEL)
# ---------------------------------------------------------------------------
async def _send_log_digest_safe(client: Any, log_channel: int, text: str) -> None:
    try:
        await client.send_message(
            chat_id=log_channel,
            text=text,
            disable_web_page_preview=True,
            disable_notification=True,
        )
    except Exception as exc:
        if _is_err(exc, FloodWait, "FloodWait"):
            w = _extract_wait_seconds(exc)
            open_breaker(log_channel, max(w, 60), reason="LOG_CHANNEL FloodWait")
        else:
            logger.debug("LOG_CHANNEL digest skipped: %s", exc)


def emit_log_digest(op_name: str, chat_id: Any, wait_s: int) -> None:
    """Queue a rate-limited LOG_CHANNEL digest without flooding or blocking."""
    global _last_digest_sent_at, _suppressed_digest_count
    log_channel = _resolve_log_channel()
    if not log_channel or _bot_client is None:
        return
    if _normalize_chat_key(chat_id) == str(log_channel):
        return
    if is_breaker_open(log_channel) or is_breaker_open(None):
        _suppressed_digest_count += 1
        _digest_reasons[op_name] = _digest_reasons.get(op_name, 0) + 1
        return

    now = time.monotonic()
    if now - _last_digest_sent_at < LOG_DIGEST_INTERVAL_S:
        _suppressed_digest_count += 1
        _digest_reasons[op_name] = _digest_reasons.get(op_name, 0) + 1
        return

    suppressed = _suppressed_digest_count
    _suppressed_digest_count = 0
    _digest_reasons.clear()
    _last_digest_sent_at = now

    text = (
        f"🛡️ <b>FloodShield Circuit-Breaker Alert</b>\n"
        f"• <b>Op:</b> <code>{op_name}</code>\n"
        f"• <b>Chat:</b> <code>{chat_id if chat_id is not None else 'GLOBAL'}</code>\n"
        f"• <b>Wait:</b> <code>{wait_s}s</code> (aborted immediately, no sleep)\n"
        f"• <b>Suppressed alerts:</b> <code>{suppressed}</code>"
    )
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_send_log_digest_safe(_bot_client, log_channel, text))
    except RuntimeError:
        pass


# ---------------------------------------------------------------------------
# Exception Inspection Helpers
# ---------------------------------------------------------------------------
def _is_err(exc: BaseException, cls: Type[BaseException], name: str) -> bool:
    return isinstance(exc, cls) or type(exc).__name__ == name


def _extract_wait_seconds(exc: BaseException) -> int:
    raw = getattr(exc, "value", None)
    if raw is None:
        raw = getattr(exc, "x", 0)
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def _classify_telegram_error(exc: BaseException) -> Optional[str]:
    if _is_err(exc, MessageNotModified, "MessageNotModified"):
        return "not_modified"
    if _is_err(exc, QueryIdInvalid, "QueryIdInvalid"):
        return "query_invalid"
    if _is_err(exc, UserIsBlocked, "UserIsBlocked"):
        return "user_blocked"
    if _is_err(exc, PeerIdInvalid, "PeerIdInvalid"):
        return "peer_invalid"
    if _is_err(exc, InputUserDeactivated, "InputUserDeactivated"):
        return "user_deactivated"
    if _is_err(exc, MessageDeleteForbidden, "MessageDeleteForbidden"):
        return "message_gone"
    if _is_err(exc, MessageIdInvalid, "MessageIdInvalid"):
        return "message_gone"
    if _is_err(exc, ChatWriteForbidden, "ChatWriteForbidden"):
        return "forbidden"
    if _is_err(exc, ChannelPrivate, "ChannelPrivate"):
        return "forbidden"
    if _is_err(exc, ChannelInvalid, "ChannelInvalid"):
        return "peer_invalid"
    if _is_err(exc, UsernameInvalid, "UsernameInvalid"):
        return "peer_invalid"
    if _is_err(exc, UsernameNotModified, "UsernameNotModified"):
        return "not_modified"
    if _is_err(exc, ChatAdminRequired, "ChatAdminRequired"):
        return "forbidden"
    if isinstance(exc, RPCError):
        return "rpc_error"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, OSError, ConnectionError)):
        return "network_error"
    return None


# ---------------------------------------------------------------------------
# Core Telegram Guard (`tg_call` / `tg_call_ex`)
# ---------------------------------------------------------------------------
def _effective_edit_interval(
    op_name: str, dedup_key: Optional[str], min_interval: Optional[float], force: bool
) -> float:
    if force:
        return 0.0
    if min_interval is not None:
        return max(0.0, float(min_interval))
    if dedup_key is not None:
        if "edit" in op_name or dedup_key.startswith(("edit:", "progress:", "status:")):
            return DEFAULT_PROGRESS_EDIT_INTERVAL
        return DEFAULT_PROGRESS_EDIT_INTERVAL
    return 0.0


async def _pace_telegram_call(chat_id: Any, op_name: str, cost: Optional[float]) -> None:
    if cost is not None:
        op_cost = max(0.0, float(cost))
    elif op_name.startswith(("get_", "answer")):
        op_cost = 0.25
    else:
        op_cost = 1.0

    if op_cost <= 0.0:
        return

    global_wait = _global_bucket.reserve(op_cost)
    if global_wait > 0.0:
        await asyncio.sleep(global_wait)

    chat_key = _normalize_chat_key(chat_id)
    if chat_key is not None:
        bucket = _chat_buckets.get(chat_key)
        if bucket is None:
            if _is_group_chat(chat_id):
                bucket = TokenBucket(DEFAULT_GROUP_RATE, DEFAULT_GROUP_BURST)
            else:
                bucket = TokenBucket(DEFAULT_PM_RATE, DEFAULT_PM_BURST)
            _chat_buckets[chat_key] = bucket
        chat_wait = bucket.reserve(op_cost)
        if chat_wait > 0.0:
            await asyncio.sleep(chat_wait)


async def _invoke_once(coro_factory: Callable[[], Awaitable[T]]) -> T:
    if inspect.iscoroutine(coro_factory):
        return await coro_factory
    res = coro_factory()
    if inspect.isawaitable(res):
        return await res
    return res  # type: ignore[return-value]


async def _tg_call_core(
    coro_factory: Callable[[], Awaitable[T]],
    chat_id: Any = None,
    op_name: str = "tg",
    dedup_key: Optional[str] = None,
    *,
    fallback: Any = None,
    min_interval: Optional[float] = None,
    force: bool = False,
    payload_hash: Optional[int] = None,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    cost: Optional[float] = None,
    bypass_pacing: bool = False,
) -> ShieldOutcome:
    rem = breaker_remaining(chat_id)
    if rem > 0.0:
        logger.debug("🛡️ Breaker active (%.1fs left) — aborted %s for %s", rem, op_name, chat_id)
        return ShieldOutcome(ok=False, value=fallback, reason="breaker_open", wait_s=math.ceil(rem))

    if dedup_key is not None:
        if not force and payload_hash is not None and _last_payload_hashes.get(dedup_key) == payload_hash:
            return ShieldOutcome(ok=False, value=fallback, reason="deduped_identical")

        interval = _effective_edit_interval(op_name, dedup_key, min_interval, force)
        if interval > 0.0:
            last_ts = _dedup_timestamps.get(dedup_key)
            if last_ts is not None and (time.monotonic() - last_ts) < interval:
                return ShieldOutcome(ok=False, value=fallback, reason="coalesced")

    if not bypass_pacing:
        await _pace_telegram_call(chat_id, op_name, cost)
        rem_after = breaker_remaining(chat_id)
        if rem_after > 0.0:
            return ShieldOutcome(
                ok=False, value=fallback, reason="breaker_open", wait_s=math.ceil(rem_after)
            )

    if dedup_key is not None:
        _dedup_timestamps[dedup_key] = time.monotonic()

    loop_state = _get_loop_state()
    can_retry = not inspect.iscoroutine(coro_factory)

    try:
        async with loop_state.tg_semaphore:
            result = await _invoke_once(coro_factory)
        if dedup_key is not None and payload_hash is not None:
            _last_payload_hashes[dedup_key] = payload_hash
        return ShieldOutcome(ok=True, value=result, reason="ok")

    except BaseException as exc:
        if passthrough_errors and isinstance(exc, passthrough_errors):
            raise

        if _is_err(exc, FloodWait, "FloodWait"):
            wait_s = _extract_wait_seconds(exc)
            if wait_s > SHORT_WAIT_THRESHOLD:
                open_breaker(chat_id, wait_s, reason=f"FloodWait({wait_s}s) on {op_name}")
                emit_log_digest(op_name, chat_id, wait_s)
                return ShieldOutcome(
                    ok=False, value=fallback, reason="flood_wait_long", wait_s=wait_s, error=exc
                )

            if not can_retry:
                open_breaker(chat_id, max(wait_s, 1), reason=f"Non-retryable FloodWait({wait_s}s)")
                return ShieldOutcome(
                    ok=False, value=fallback, reason="flood_wait_long", wait_s=wait_s, error=exc
                )

            sleep_s = max(0.0, float(wait_s)) + SHORT_WAIT_BUFFER_S
            logger.warning(
                "⏳ Short FloodWait %ds on %s (chat=%s) — sleeping %.2fs then retrying once",
                wait_s,
                op_name,
                chat_id,
                sleep_s,
            )
            await asyncio.sleep(sleep_s)

            rem_retry = breaker_remaining(chat_id)
            if rem_retry > 0.0:
                return ShieldOutcome(
                    ok=False, value=fallback, reason="breaker_open", wait_s=math.ceil(rem_retry)
                )

            try:
                async with loop_state.tg_semaphore:
                    result = await _invoke_once(coro_factory)
                if dedup_key is not None and payload_hash is not None:
                    _last_payload_hashes[dedup_key] = payload_hash
                return ShieldOutcome(ok=True, value=result, reason="ok_after_retry", wait_s=wait_s)
            except BaseException as exc2:
                if passthrough_errors and isinstance(exc2, passthrough_errors):
                    raise
                if _is_err(exc2, FloodWait, "FloodWait"):
                    wait_s2 = _extract_wait_seconds(exc2)
                    open_breaker(
                        chat_id,
                        max(wait_s2, 25),
                        reason=f"Repeat FloodWait({wait_s2}s) on {op_name}",
                    )
                    emit_log_digest(op_name, chat_id, wait_s2)
                    return ShieldOutcome(
                        ok=False,
                        value=fallback,
                        reason="flood_wait_retry_failed",
                        wait_s=wait_s2,
                        error=exc2,
                    )
                classified2 = _classify_telegram_error(exc2)
                if classified2 is not None:
                    if classified2 == "not_modified" and dedup_key is not None and payload_hash is not None:
                        _last_payload_hashes[dedup_key] = payload_hash
                    logger.debug("tg_call retry %s handled (%s): %s", op_name, classified2, exc2)
                    return ShieldOutcome(ok=False, value=fallback, reason=classified2, error=exc2)
                raise

        classified = _classify_telegram_error(exc)
        if classified is not None:
            if classified == "not_modified" and dedup_key is not None and payload_hash is not None:
                _last_payload_hashes[dedup_key] = payload_hash
            if classified in ("rpc_error", "network_error"):
                logger.warning("⚠️ tg_call %s (%s) [chat=%s]: %s", op_name, classified, chat_id, exc)
            else:
                logger.debug("tg_call %s handled (%s) [chat=%s]: %s", op_name, classified, chat_id, exc)
            return ShieldOutcome(ok=False, value=fallback, reason=classified, error=exc)

        raise


async def tg_call(
    coro_factory: Callable[[], Awaitable[T]],
    chat_id: Any = None,
    op_name: str = "tg",
    dedup_key: Optional[str] = None,
    *,
    fallback: Any = None,
    min_interval: Optional[float] = None,
    force: bool = False,
    payload_hash: Optional[int] = None,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    cost: Optional[float] = None,
    bypass_pacing: bool = False,
) -> Any:
    """Execute a Telegram API call through FloodShield breaker, pacing, and coalescing."""
    outcome = await _tg_call_core(
        coro_factory,
        chat_id=chat_id,
        op_name=op_name,
        dedup_key=dedup_key,
        fallback=fallback,
        min_interval=min_interval,
        force=force,
        payload_hash=payload_hash,
        passthrough_errors=passthrough_errors,
        cost=cost,
        bypass_pacing=bypass_pacing,
    )
    _LAST_OUTCOME.set(outcome)
    return outcome.value if outcome.ok else fallback


async def tg_call_ex(
    coro_factory: Callable[[], Awaitable[T]],
    chat_id: Any = None,
    op_name: str = "tg",
    dedup_key: Optional[str] = None,
    *,
    fallback: Any = None,
    min_interval: Optional[float] = None,
    force: bool = False,
    payload_hash: Optional[int] = None,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    cost: Optional[float] = None,
    bypass_pacing: bool = False,
) -> ShieldOutcome:
    """Like tg_call(), returning full ShieldOutcome (ok, value, reason, wait_s, error)."""
    outcome = await _tg_call_core(
        coro_factory,
        chat_id=chat_id,
        op_name=op_name,
        dedup_key=dedup_key,
        fallback=fallback,
        min_interval=min_interval,
        force=force,
        payload_hash=payload_hash,
        passthrough_errors=passthrough_errors,
        cost=cost,
        bypass_pacing=bypass_pacing,
    )
    _LAST_OUTCOME.set(outcome)
    return outcome


# ---------------------------------------------------------------------------
# Convenience Telegram Wrappers
# ---------------------------------------------------------------------------
def _client_from_obj(obj: Any) -> Any:
    cli = getattr(obj, "_client", None)
    if cli is not None:
        register_bot_client(cli)
    return cli


def _compute_payload_hash(*parts: Any) -> Optional[int]:
    try:
        normalized = []
        for p in parts:
            if p is None or isinstance(p, (str, int, float, bool)):
                normalized.append(p)
            else:
                normalized.append(repr(p))
        return hash(tuple(normalized))
    except Exception:
        return None


async def safe_send_message_ex(
    client: Any,
    chat_id: Any,
    text: str,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> ShieldOutcome:
    if client is None or chat_id is None or chat_id == 0:
        return ShieldOutcome(ok=False, value=None, reason="invalid_target")
    register_bot_client(client)
    return await tg_call_ex(
        lambda: client.send_message(chat_id, text, *args, **kwargs),
        chat_id=chat_id,
        op_name="send_message",
        passthrough_errors=passthrough_errors,
    )


async def safe_send_message(
    client: Any,
    chat_id: Any,
    text: str,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    outcome = await safe_send_message_ex(
        client, chat_id, text, *args, passthrough_errors=passthrough_errors, **kwargs
    )
    return outcome.value if outcome.ok else None


async def safe_edit_text_ex(
    target: Any,
    *args: Any,
    progress: bool = False,
    force: bool = False,
    min_interval: Optional[float] = None,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> ShieldOutcome:
    if target is None:
        return ShieldOutcome(ok=False, value=None, reason="invalid_target")

    if hasattr(target, "edit_text") or hasattr(target, "edit"):
        chat_id = target.chat.id if getattr(target, "chat", None) else None
        msg_id = getattr(target, "id", None)
        _client_from_obj(target)
        edit_fn = getattr(target, "edit_text", None) or getattr(target, "edit")
        text_arg = args[0] if args else kwargs.get("text", "")
        markup_arg = kwargs.get("reply_markup")
        dedup_key = f"{'progress' if progress else 'edit'}:{chat_id}:{msg_id}"
        eff_interval = min_interval if min_interval is not None else (DEFAULT_PROGRESS_EDIT_INTERVAL if progress else 0.0)
        return await tg_call_ex(
            lambda: edit_fn(*args, **kwargs),
            chat_id=chat_id,
            op_name="edit_progress" if progress else "edit_text",
            dedup_key=dedup_key,
            min_interval=eff_interval,
            force=force,
            payload_hash=_compute_payload_hash(text_arg, markup_arg, kwargs.get("parse_mode")),
            passthrough_errors=passthrough_errors,
        )

    if hasattr(target, "edit_message_text"):
        # Client or CallbackQuery
        if hasattr(target, "message") and getattr(target, "message", None) is not None:
            msg = target.message
            chat_id = msg.chat.id if getattr(msg, "chat", None) else None
            msg_id = getattr(msg, "id", None)
            _client_from_obj(target)
            text_arg = args[0] if args else kwargs.get("text", "")
            dedup_key = f"{'progress' if progress else 'edit'}:{chat_id}:{msg_id}"
            eff_interval = min_interval if min_interval is not None else (DEFAULT_PROGRESS_EDIT_INTERVAL if progress else 0.0)
            return await tg_call_ex(
                lambda: target.edit_message_text(*args, **kwargs),
                chat_id=chat_id,
                op_name="edit_progress" if progress else "edit_text",
                dedup_key=dedup_key,
                min_interval=eff_interval,
                force=force,
                payload_hash=_compute_payload_hash(text_arg, kwargs.get("reply_markup"), kwargs.get("parse_mode")),
                passthrough_errors=passthrough_errors,
            )
        # Client.edit_message_text(chat_id, message_id, text, ...)
        register_bot_client(target)
        chat_id = args[0] if len(args) > 0 else kwargs.get("chat_id")
        msg_id = args[1] if len(args) > 1 else kwargs.get("message_id")
        text_arg = args[2] if len(args) > 2 else kwargs.get("text", "")
        dedup_key = f"{'progress' if progress else 'edit'}:{chat_id}:{msg_id}"
        eff_interval = min_interval if min_interval is not None else (DEFAULT_PROGRESS_EDIT_INTERVAL if progress else 0.0)
        return await tg_call_ex(
            lambda: target.edit_message_text(*args, **kwargs),
            chat_id=chat_id,
            op_name="edit_progress" if progress else "edit_text",
            dedup_key=dedup_key,
            min_interval=eff_interval,
            force=force,
            payload_hash=_compute_payload_hash(text_arg, kwargs.get("reply_markup"), kwargs.get("parse_mode")),
            passthrough_errors=passthrough_errors,
        )

    return ShieldOutcome(ok=False, value=None, reason="invalid_target")


async def safe_edit_text(
    target: Any,
    *args: Any,
    progress: bool = False,
    force: bool = False,
    min_interval: Optional[float] = None,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    outcome = await safe_edit_text_ex(
        target,
        *args,
        progress=progress,
        force=force,
        min_interval=min_interval,
        passthrough_errors=passthrough_errors,
        **kwargs,
    )
    return outcome.value if outcome.ok else None


async def safe_edit_reply_markup(
    target: Any,
    reply_markup: Any = None,
    *,
    force: bool = False,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if target is None:
        return None
    if hasattr(target, "edit_message_reply_markup"):
        msg = getattr(target, "message", None) or target
        chat_id = msg.chat.id if getattr(msg, "chat", None) else None
        msg_id = getattr(msg, "id", None)
        _client_from_obj(target)
        return await tg_call(
            lambda: target.edit_message_reply_markup(reply_markup=reply_markup, **kwargs),
            chat_id=chat_id,
            op_name="edit_reply_markup",
            dedup_key=f"markup:{chat_id}:{msg_id}",
            min_interval=0.0,
            force=force,
            payload_hash=_compute_payload_hash(reply_markup),
            passthrough_errors=passthrough_errors,
        )
    if hasattr(target, "edit_reply_markup"):
        chat_id = target.chat.id if getattr(target, "chat", None) else None
        msg_id = getattr(target, "id", None)
        _client_from_obj(target)
        return await tg_call(
            lambda: target.edit_reply_markup(reply_markup=reply_markup, **kwargs),
            chat_id=chat_id,
            op_name="edit_reply_markup",
            dedup_key=f"markup:{chat_id}:{msg_id}",
            min_interval=0.0,
            force=force,
            payload_hash=_compute_payload_hash(reply_markup),
            passthrough_errors=passthrough_errors,
        )
    return None


async def safe_edit_message_media(
    client: Any,
    chat_id: Any,
    message_id: int,
    media: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if client is None or chat_id is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.edit_message_media(chat_id, message_id, media, *args, **kwargs),
        chat_id=chat_id,
        op_name="edit_media",
        passthrough_errors=passthrough_errors,
    )


async def safe_reply_text(
    message: Any,
    text: str,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if message is None:
        return None
    chat_id = message.chat.id if getattr(message, "chat", None) else None
    _client_from_obj(message)
    return await tg_call(
        lambda: message.reply_text(text, *args, **kwargs),
        chat_id=chat_id,
        op_name="reply_text",
        passthrough_errors=passthrough_errors,
    )


async def safe_reply_photo(
    message: Any,
    photo: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if message is None:
        return None
    chat_id = message.chat.id if getattr(message, "chat", None) else None
    _client_from_obj(message)
    return await tg_call(
        lambda: message.reply_photo(photo, *args, **kwargs),
        chat_id=chat_id,
        op_name="reply_photo",
        passthrough_errors=passthrough_errors,
    )


async def safe_reply_document(
    message: Any,
    document: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if message is None:
        return None
    chat_id = message.chat.id if getattr(message, "chat", None) else None
    _client_from_obj(message)
    return await tg_call(
        lambda: message.reply_document(document, *args, **kwargs),
        chat_id=chat_id,
        op_name="reply_document",
        passthrough_errors=passthrough_errors,
    )


async def safe_reply_cached_media(
    message: Any,
    file_id: str,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if message is None:
        return None
    chat_id = message.chat.id if getattr(message, "chat", None) else None
    _client_from_obj(message)
    return await tg_call(
        lambda: message.reply_cached_media(file_id, *args, **kwargs),
        chat_id=chat_id,
        op_name="reply_cached_media",
        passthrough_errors=passthrough_errors,
    )


async def safe_answer_callback(
    query: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if query is None:
        return None
    _client_from_obj(query)
    user = getattr(query, "from_user", None)
    chat_id = user.id if user is not None else None
    return await tg_call(
        lambda: query.answer(*args, **kwargs),
        chat_id=chat_id,
        op_name="answer_callback",
        passthrough_errors=passthrough_errors,
        cost=0.25,
    )


async def safe_answer_inline(
    query: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if query is None:
        return None
    _client_from_obj(query)
    user = getattr(query, "from_user", None)
    chat_id = user.id if user is not None else None
    return await tg_call(
        lambda: query.answer(*args, **kwargs),
        chat_id=chat_id,
        op_name="answer_inline",
        passthrough_errors=passthrough_errors,
        cost=0.25,
    )


async def safe_copy_message_ex(
    target: Any,
    chat_id: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> ShieldOutcome:
    if target is None or chat_id is None or chat_id == 0:
        return ShieldOutcome(ok=False, value=None, reason="invalid_target")
    if hasattr(target, "copy"):
        _client_from_obj(target)
        return await tg_call_ex(
            lambda: target.copy(chat_id, *args, **kwargs),
            chat_id=chat_id,
            op_name="copy_message",
            passthrough_errors=passthrough_errors,
        )
    register_bot_client(target)
    return await tg_call_ex(
        lambda: target.copy_message(chat_id, *args, **kwargs),
        chat_id=chat_id,
        op_name="copy_message",
        passthrough_errors=passthrough_errors,
    )


async def safe_copy_message(
    target: Any,
    chat_id: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    outcome = await safe_copy_message_ex(
        target, chat_id, *args, passthrough_errors=passthrough_errors, **kwargs
    )
    return outcome.value if outcome.ok else None


async def safe_send_cached_media_ex(
    client: Any,
    chat_id: Any,
    file_id: str,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> ShieldOutcome:
    if client is None or chat_id is None or chat_id == 0:
        return ShieldOutcome(ok=False, value=None, reason="invalid_target")
    register_bot_client(client)
    return await tg_call_ex(
        lambda: client.send_cached_media(chat_id, file_id, *args, **kwargs),
        chat_id=chat_id,
        op_name="send_cached_media",
        passthrough_errors=passthrough_errors,
    )


async def safe_send_cached_media(
    client: Any,
    chat_id: Any,
    file_id: str,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    outcome = await safe_send_cached_media_ex(
        client, chat_id, file_id, *args, passthrough_errors=passthrough_errors, **kwargs
    )
    return outcome.value if outcome.ok else None


async def safe_delete_message(message: Any, *args: Any, **kwargs: Any) -> Any:
    if message is None:
        return None
    chat_id = message.chat.id if getattr(message, "chat", None) else None
    _client_from_obj(message)
    return await tg_call(
        lambda: message.delete(*args, **kwargs),
        chat_id=chat_id,
        op_name="delete_message",
        cost=0.25,
    )


async def safe_get_chat(
    client: Any,
    chat_id: Any,
    *,
    cache_ttl: float = 0.0,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
) -> Any:
    if client is None or chat_id is None:
        return None
    register_bot_client(client)

    async def _fetch() -> Any:
        return await tg_call(
            lambda: client.get_chat(chat_id),
            chat_id=chat_id,
            op_name="get_chat",
            passthrough_errors=passthrough_errors,
            cost=0.25,
        )

    if cache_ttl > 0.0:
        return await dedup_async(f"tg:get_chat:{chat_id}", _fetch, ttl=cache_ttl, cache_none=False)
    return await _fetch()


async def safe_get_chat_member(
    client: Any,
    chat_id: Any,
    user_id: Any,
    *,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
) -> Any:
    if client is None or chat_id is None or user_id is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.get_chat_member(chat_id, user_id),
        chat_id=chat_id,
        op_name="get_chat_member",
        passthrough_errors=passthrough_errors,
        cost=0.25,
    )


async def safe_get_users(
    client: Any,
    user_ids: Any,
    *,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
) -> Any:
    if client is None or user_ids is None or user_ids == 0:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.get_users(user_ids),
        chat_id=user_ids if isinstance(user_ids, (int, str)) else None,
        op_name="get_users",
        passthrough_errors=passthrough_errors,
        cost=0.25,
    )


async def safe_get_messages(
    client: Any,
    chat_id: Any,
    message_ids: Any,
    *,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
) -> Any:
    if client is None or chat_id is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.get_messages(chat_id, message_ids),
        chat_id=chat_id,
        op_name="get_messages",
        passthrough_errors=passthrough_errors,
        cost=0.25,
    )


async def safe_download_media(
    client: Any,
    message: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if client is None or message is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.download_media(message, *args, **kwargs),
        op_name="download_media",
        passthrough_errors=passthrough_errors,
        cost=0.25,
    )


async def safe_leave_chat(client: Any, chat_id: Any) -> Any:
    if client is None or chat_id is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.leave_chat(chat_id),
        chat_id=chat_id,
        op_name="leave_chat",
    )


async def safe_pin_message(message: Any, *args: Any, **kwargs: Any) -> Any:
    if message is None:
        return None
    chat_id = message.chat.id if getattr(message, "chat", None) else None
    _client_from_obj(message)
    return await tg_call(
        lambda: message.pin(*args, **kwargs),
        chat_id=chat_id,
        op_name="pin_message",
    )


async def safe_unpin_message(message: Any, *args: Any, **kwargs: Any) -> Any:
    if message is None:
        return None
    chat_id = message.chat.id if getattr(message, "chat", None) else None
    _client_from_obj(message)
    return await tg_call(
        lambda: message.unpin(*args, **kwargs),
        chat_id=chat_id,
        op_name="unpin_message",
    )


async def safe_unpin_all(client: Any, chat_id: Any) -> Any:
    if client is None or chat_id is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.unpin_all_chat_messages(chat_id),
        chat_id=chat_id,
        op_name="unpin_all",
    )


async def safe_promote_chat_member(
    client: Any,
    chat_id: Any,
    user_id: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if client is None or chat_id is None or user_id is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.promote_chat_member(chat_id, user_id, *args, **kwargs),
        chat_id=chat_id,
        op_name="promote_chat_member",
        passthrough_errors=passthrough_errors,
    )


async def safe_create_chat_invite_link(
    client: Any,
    chat_id: Any,
    *args: Any,
    passthrough_errors: Tuple[Type[BaseException], ...] = (),
    **kwargs: Any,
) -> Any:
    if client is None or chat_id is None:
        return None
    register_bot_client(client)
    return await tg_call(
        lambda: client.create_chat_invite_link(chat_id, *args, **kwargs),
        chat_id=chat_id,
        op_name="create_invite_link",
        passthrough_errors=passthrough_errors,
    )


async def safe_get_chat_members_count(client: Any, chat_id: Any) -> int:
    if client is None or chat_id is None:
        return 0
    register_bot_client(client)
    res = await tg_call(
        lambda: client.get_chat_members_count(chat_id),
        chat_id=chat_id,
        op_name="get_chat_members_count",
        fallback=0,
        cost=0.25,
    )
    return int(res or 0)


# ---------------------------------------------------------------------------
# General Singleflight + TTLCache Deduplicator (Search, IMDb, Metadata)
# ---------------------------------------------------------------------------
async def dedup_async(
    key: str,
    coro_factory: Callable[[], Awaitable[T]],
    *,
    ttl: float = 120.0,
    cache_none: bool = False,
) -> T:
    """Memoize & coalesce concurrent identical async calls via TTLCache + singleflight."""
    now = time.monotonic()
    if ttl > 0.0:
        entry = _general_cache.get(key)
        if entry is not None:
            cached_val, expiry = entry
            if expiry > now:
                return cached_val
            _general_cache.pop(key, None)

    loop_state = _get_loop_state()
    inflight = loop_state.inflight_dedup.get(key)
    if inflight is not None:
        return await asyncio.shield(inflight)

    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    loop_state.inflight_dedup[key] = fut
    try:
        result = await _invoke_once(coro_factory)
        if ttl > 0.0 and (result is not None or cache_none):
            _general_cache[key] = (result, time.monotonic() + float(ttl))
        if not fut.done():
            fut.set_result(result)
        return result
    except BaseException as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        loop_state.inflight_dedup.pop(key, None)


def invalidate_cache_prefix(prefix: str) -> None:
    """Invalidate matching keys in _general_cache (e.g. after file save/delete)."""
    keys = [k for k in list(_general_cache.keys()) if isinstance(k, str) and k.startswith(prefix)]
    for k in keys:
        _general_cache.pop(k, None)


# ---------------------------------------------------------------------------
# External HTTP API Guard (`http_get_text` / `http_get_json`)
# ---------------------------------------------------------------------------
def _parse_retry_after(header_val: Optional[str]) -> Optional[int]:
    if not header_val:
        return None
    raw = str(header_val).strip()
    if not raw:
        return None
    try:
        return max(0, math.ceil(float(raw)))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt is not None:
            delta = dt.timestamp() - time.time()
            return max(0, math.ceil(delta))
    except Exception:
        pass
    return None


async def _get_http_session() -> Any:
    if aiohttp is None:
        raise RuntimeError("aiohttp is not installed in this environment")
    loop_state = _get_loop_state()
    sess = loop_state.http_session
    if sess is None or getattr(sess, "closed", False):
        connector = aiohttp.TCPConnector(limit=64, ttl_dns_cache=300)
        loop_state.http_session = aiohttp.ClientSession(connector=connector)
    return loop_state.http_session


async def close_http_sessions() -> None:
    """Close any open shared aiohttp ClientSessions cleanly on shutdown."""
    for state in list(_loop_states.values()):
        sess = state.http_session
        state.http_session = None
        if sess is not None and not getattr(sess, "closed", False):
            try:
                await sess.close()
            except Exception as exc:
                logger.debug("Error closing HTTP session: %s", exc)


async def _http_fetch_once(
    sess: Any,
    url: str,
    *,
    kind: str,
    params: Optional[Dict[str, Any]],
    headers: Optional[Dict[str, Any]],
    timeout_s: float,
    ssl: Optional[bool],
) -> Tuple[int, Optional[int], Any]:
    req_kwargs: Dict[str, Any] = {}
    if params is not None:
        req_kwargs["params"] = params
    if headers is not None:
        req_kwargs["headers"] = headers
    if ssl is not None:
        req_kwargs["ssl"] = ssl
    if aiohttp is not None:
        req_kwargs["timeout"] = aiohttp.ClientTimeout(
            total=float(timeout_s), connect=min(5.0, float(timeout_s))
        )
    else:
        req_kwargs["timeout"] = float(timeout_s)

    async with sess.get(url, **req_kwargs) as resp:
        status = int(getattr(resp, "status", 200))
        resp_headers = getattr(resp, "headers", {}) or {}
        retry_after = _parse_retry_after(resp_headers.get("Retry-After"))
        if status == 429 or (status == 503 and retry_after is not None):
            return status, retry_after, None
        if status >= 400:
            return status, retry_after, None
        if kind == "json":
            if hasattr(resp, "json"):
                try:
                    return status, retry_after, await resp.json(content_type=None)
                except TypeError:
                    return status, retry_after, await resp.json()
            body = await resp.text()
            return status, retry_after, json.loads(body)
        body = await resp.text()
        return status, retry_after, body


async def _http_get_guarded(
    url: str,
    *,
    kind: str,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, Any]] = None,
    timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
    cache_ttl: float = DEFAULT_HTTP_CACHE_TTL_S,
    ssl: Optional[bool] = None,
    dedup: bool = True,
    session: Any = None,
) -> Any:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.netloc or "default").lower()

    params_key = tuple(sorted((str(k), str(v)) for k, v in (params or {}).items()))
    cache_key = f"http:{kind}:{url}:{params_key}"

    now = time.monotonic()
    if dedup and cache_ttl > 0.0:
        entry = _http_cache.get(cache_key)
        if entry is not None:
            cached_val, expiry = entry
            if expiry > now:
                return cached_val
            _http_cache.pop(cache_key, None)

    rem = http_breaker_remaining(host)
    if rem > 0.0:
        logger.debug("🌐 HTTP breaker active (%.1fs left) — aborted %s", rem, host)
        return None

    loop_state = _get_loop_state()
    if dedup:
        inflight = loop_state.inflight_http.get(cache_key)
        if inflight is not None:
            return await asyncio.shield(inflight)

    loop = asyncio.get_running_loop()
    fut: Optional[asyncio.Future] = None
    if dedup:
        fut = loop.create_future()
        loop_state.inflight_http[cache_key] = fut

    try:
        sess = session if session is not None else await _get_http_session()
        client_errors: Tuple[Type[BaseException], ...] = (
            asyncio.TimeoutError,
            TimeoutError,
            OSError,
            json.JSONDecodeError,
            ValueError,
        )
        if aiohttp is not None:
            client_errors = client_errors + (aiohttp.ClientError,)

        try:
            status, retry_after, data = await _http_fetch_once(
                sess,
                url,
                kind=kind,
                params=params,
                headers=headers,
                timeout_s=timeout_s,
                ssl=ssl,
            )
        except client_errors as exc:
            logger.warning("🌐 HTTP error [%s]: %s", host, exc)
            data = None
            status = 0
            retry_after = None

        if status == 429 or (status == 503 and retry_after is not None):
            wait_s = retry_after if retry_after is not None else 30
            if wait_s > SHORT_WAIT_THRESHOLD:
                open_http_breaker(host, wait_s, reason=f"HTTP {status} Retry-After={wait_s}s")
                data = None
            else:
                sleep_s = max(0.0, float(wait_s)) + SHORT_WAIT_BUFFER_S
                logger.warning(
                    "⏳ HTTP %d on %s — sleeping %.2fs then retrying once",
                    status,
                    host,
                    sleep_s,
                )
                await asyncio.sleep(sleep_s)
                if is_http_breaker_open(host):
                    data = None
                else:
                    try:
                        status2, retry_after2, data2 = await _http_fetch_once(
                            sess,
                            url,
                            kind=kind,
                            params=params,
                            headers=headers,
                            timeout_s=timeout_s,
                            ssl=ssl,
                        )
                    except client_errors as exc2:
                        logger.warning("🌐 HTTP retry error [%s]: %s", host, exc2)
                        status2, retry_after2, data2 = 0, None, None

                    if status2 == 429 or (status2 == 503 and retry_after2 is not None):
                        open_http_breaker(
                            host,
                            max(retry_after2 or 30, 30),
                            reason=f"Repeat HTTP {status2}",
                        )
                        data = None
                    elif status2 >= 400 or status2 == 0:
                        data = None
                    else:
                        data = data2
        elif status >= 400:
            logger.warning("🌐 HTTP %d [%s] — skipping", status, host)
            data = None

        if dedup and cache_ttl > 0.0 and data is not None:
            _http_cache[cache_key] = (data, time.monotonic() + float(cache_ttl))

        if fut is not None and not fut.done():
            fut.set_result(data)
        return data
    except BaseException as exc:
        if fut is not None and not fut.done():
            fut.set_result(None)
        logger.warning("🌐 HTTP unexpected guard error [%s]: %s", host, exc)
        return None
    finally:
        if dedup:
            loop_state.inflight_http.pop(cache_key, None)


async def http_get_text(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, Any]] = None,
    timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
    cache_ttl: float = DEFAULT_HTTP_CACHE_TTL_S,
    ssl: Optional[bool] = None,
    dedup: bool = True,
    session: Any = None,
) -> Optional[str]:
    """Rate-limited, 429-circuit-broken, TTLCache-deduplicated HTTP GET returning text."""
    return await _http_get_guarded(
        url,
        kind="text",
        params=params,
        headers=headers,
        timeout_s=timeout_s,
        cache_ttl=cache_ttl,
        ssl=ssl,
        dedup=dedup,
        session=session,
    )


async def http_get_json(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, Any]] = None,
    timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
    cache_ttl: float = DEFAULT_HTTP_CACHE_TTL_S,
    ssl: Optional[bool] = None,
    dedup: bool = True,
    session: Any = None,
) -> Optional[Any]:
    """Rate-limited, 429-circuit-broken, TTLCache-deduplicated HTTP GET returning JSON."""
    return await _http_get_guarded(
        url,
        kind="json",
        params=params,
        headers=headers,
        timeout_s=timeout_s,
        cache_ttl=cache_ttl,
        ssl=ssl,
        dedup=dedup,
        session=session,
    )
