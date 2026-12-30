"""Stylish Small-Caps Text & Koyeb-Free Observability Logger."""

from __future__ import annotations

import inspect
import logging
import logging.handlers
import re
import sys
from typing import Any, Optional

# 512 KB cap for Koyeb free-tier disk safety
MAX_LOG_BYTES = 524_288
MAX_LOG_BACKUPS = 1

# Strict 1-emoji-per-line palette
ALLOWED_EMOJIS = ("✅", "❌", "⚠️", "🚀", "🔧", "📦", "🧹", "🔥")

_SMALLCAPS_TABLE = str.maketrans({
    "a": "ᴀ", "b": "ʙ", "c": "ᴄ", "d": "ᴅ", "e": "ᴇ", "f": "ꜰ", "g": "ɢ",
    "h": "ʜ", "i": "ɪ", "j": "ᴊ", "k": "ᴋ", "l": "ʟ", "m": "ᴍ", "n": "ɴ",
    "o": "ᴏ", "p": "ᴘ", "q": "ǫ", "r": "ʀ", "s": "ꜱ", "t": "ᴛ", "u": "ᴜ",
    "v": "ᴠ", "w": "ᴡ", "x": "x", "y": "ʏ", "z": "ᴢ",
    "A": "ᴀ", "B": "ʙ", "C": "ᴄ", "D": "ᴅ", "E": "ᴇ", "F": "ꜰ", "G": "ɢ",
    "H": "ʜ", "I": "ɪ", "J": "ᴊ", "K": "ᴋ", "L": "ʟ", "M": "ᴍ", "N": "ɴ",
    "O": "ᴏ", "P": "ᴘ", "Q": "ǫ", "R": "ʀ", "S": "ꜱ", "T": "ᴛ", "U": "ᴜ",
    "V": "ᴠ", "W": "ᴡ", "X": "x", "Y": "ʏ", "Z": "ᴢ",
})

# Tokens that must NEVER be converted to small-caps
_PROTECTED_RE = re.compile(
    r"("
    r"<[^>]+>"                                                          # HTML tags
    r"|\{\{|\}\}|\{[^{}]*\}"                                            # format placeholders
    r"|(?:https?|tg)://[^\s<>\"'`]+"                                    # URLs
    r"|(?:t\.me|telegram\.me|telegram\.dog)/[^\s<>\"'`]+"               # Telegram short URLs
    r"|[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9-.]+"                  # emails / UPI IDs
    r"|(?<![\w/])@[A-Za-z0-9_]{3,}"                                     # @mentions
    r"|(?<![\w/])/[a-z][a-z0-9_]{1,31}\b"                               # /commands
    r"|&[A-Za-z0-9#]+;"                                                 # HTML entities
    r"|%(?:\([^)]+\))?[#0\- +]?(?:\d+|\*)?(?:\.(?:\d+|\*))?[diouxXeEfFgGcrsab%]"  # printf specs
    r")"
)

_EMOJI_STRIP_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U00002300-\U000023FF"
    "\U00002B00-\U00002BFF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "\U000020E3"
    "]+",
    flags=re.UNICODE,
)

# Secret / PII redaction patterns
_BOT_TOKEN_RE = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{20,64}\b")
_DB_URI_RE = re.compile(r"(?i)\b(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|redis|amqps?)://[^\s'\"`<>]+")
_URI_CREDS_RE = re.compile(r"(?i)\b(https?)://([^\s:@/]+):([^\s@/]+)@")
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(api_hash|api_key|bot_token|token|secret|password|passwd|shortlink_api|verify2_api|auth_token|session_string)\b\s*([:=])\s*(['\"]?)([^\s,'\";]+)\3"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9-.]+\b")
_HEX_SECRET_RE = re.compile(r"(?i)\b(hash|key|secret|token)[=: ]+([0-9a-f]{24,64})\b")

_LEVEL_LABELS = {
    "DEBUG": "ᴅᴇʙᴜɢ",
    "INFO": "ɪɴꜰᴏ",
    "WARNING": "ᴡᴀʀɴ",
    "WARN": "ᴡᴀʀɴ",
    "ERROR": "ᴇʀʀᴏʀ",
    "CRITICAL": "ᴄʀɪᴛ",
}


def to_smallcaps(text: Any) -> str:
    """Convert ASCII A-Z/a-z to Unicode small-caps without breaking tags, URLs, or {placeholders}."""
    if text is None:
        return ""
    s = text if isinstance(text, str) else str(text)
    if not s:
        return ""
    parts = _PROTECTED_RE.split(s)
    out = []
    for idx, part in enumerate(parts):
        if not part:
            continue
        if idx % 2 == 1:
            out.append(part)
        else:
            out.append(part.translate(_SMALLCAPS_TABLE))
    return "".join(out)


def redact_secrets(text: str) -> str:
    """Strip tokens, credentials, DB passwords, API keys, and emails before logging."""
    if not text:
        return ""
    cleaned = _BOT_TOKEN_RE.sub("[token]", text)
    cleaned = _DB_URI_RE.sub("db://***", cleaned)
    cleaned = _URI_CREDS_RE.sub(r"\1://***:***@", cleaned)
    cleaned = _BEARER_RE.sub("bearer ***", cleaned)
    cleaned = _KV_SECRET_RE.sub(r"\1\2***", cleaned)
    cleaned = _HEX_SECRET_RE.sub(r"\1=***", cleaned)
    cleaned = _EMAIL_RE.sub("***@***", cleaned)
    return cleaned


def _single_line(text: str) -> str:
    return re.sub(r"[\r\n\t]+", " ", text).strip()


def _collapse_spaces(text: str) -> str:
    return re.sub(r"\s{2,}", " ", text).strip()


def strip_emojis(text: str) -> str:
    return _collapse_spaces(_EMOJI_STRIP_RE.sub("", text))


def pick_emoji(levelno: int, raw_msg: str) -> str:
    """Select strictly one short emoji from the allowed Koyeb palette."""
    for em in ALLOWED_EMOJIS:
        if em in raw_msg:
            return em
    if levelno >= logging.CRITICAL:
        return "🔥"
    if levelno >= logging.ERROR:
        return "❌"
    if levelno >= logging.WARNING:
        return "⚠️"
    lower = raw_msg.lower()
    if any(w in lower for w in ("clean", "clear", "prune", "sweep", "evict", "purge", "gc")):
        return "🧹"
    if any(w in lower for w in ("start", "boot", "ready", "listen", "launch", "online", "started")):
        return "🚀"
    if any(w in lower for w in ("db", "cache", "index", "save", "file", "store", "mongo", "pack")):
        return "📦"
    if any(w in lower for w in ("config", "setting", "health", "tune", "init", "setup", "fix", "ping")):
        return "🔧"
    if any(w in lower for w in ("fast", "hot", "limit", "overload", "burst", "speed")):
        return "🔥"
    return "✅"


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


class KoyebSafeFormatter(logging.Formatter):
    """Single-line, small-caps, 1-emoji, PII/secret-safe formatter for Koyeb free tier."""

    def __init__(self, fmt: Optional[str] = None, datefmt: Optional[str] = None, style: str = "%"):
        super().__init__(fmt=fmt, datefmt=datefmt, style=style)

    def format(self, record: logging.LogRecord) -> str:
        # Never emit multi-line tracebacks into Koyeb logs or Logs.txt
        exc_name = ""
        if record.exc_info and record.exc_info[0] is not None:
            exc_name = record.exc_info[0].__name__

        try:
            raw_msg = record.getMessage()
        except Exception:
            raw_msg = str(record.msg)

        safe_msg = _single_line(redact_secrets(raw_msg))
        emoji = pick_emoji(record.levelno, safe_msg)

        ctx_raw = getattr(record, "ctx", None)
        short_msg = safe_msg

        if ctx_raw is None:
            if " | " in safe_msg:
                short_msg, ctx_raw = safe_msg.split(" | ", 1)
            elif " • " in safe_msg:
                short_msg, ctx_raw = safe_msg.split(" • ", 1)
            elif exc_name:
                ctx_raw = f"err={exc_name}"
            else:
                ctx_raw = f"mod={record.module}"
        else:
            ctx_raw = _single_line(redact_secrets(str(ctx_raw)))
            if exc_name and "err=" not in ctx_raw:
                ctx_raw = f"{ctx_raw} err={exc_name}"

        short_msg = strip_emojis(short_msg) or "ok"
        ctx_clean = strip_emojis(ctx_raw) or f"mod={record.module}"

        short_msg = _truncate(short_msg, 140)
        ctx_clean = _truncate(ctx_clean, 80)

        level_sc = _LEVEL_LABELS.get(record.levelname, to_smallcaps(record.levelname))
        msg_sc = to_smallcaps(short_msg)
        ctx_sc = to_smallcaps(ctx_clean)

        return f"[{level_sc}] • {emoji} • {msg_sc} • {ctx_sc}"


class KoyebRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """RotatingFileHandler capped at 512KB (1 backup) so Koyeb free disk never fills."""

    def __init__(
        self,
        filename: str = "Logs.txt",
        mode: str = "a",
        maxBytes: int = MAX_LOG_BYTES,
        backupCount: int = MAX_LOG_BACKUPS,
        encoding: Optional[str] = "utf-8",
        delay: bool = False,
    ):
        capped_bytes = min(int(maxBytes), MAX_LOG_BYTES) if maxBytes else MAX_LOG_BYTES
        capped_backups = min(int(backupCount), MAX_LOG_BACKUPS)
        super().__init__(
            filename=filename,
            mode=mode,
            maxBytes=capped_bytes,
            backupCount=capped_backups,
            encoding=encoding or "utf-8",
            delay=delay,
        )


def setup_logging(log_file: str = "Logs.txt", level: int = logging.INFO) -> logging.Logger:
    """Configure root logging with KoyebSafeFormatter, stdout, and 512KB rotating Logs.txt."""
    root = logging.getLogger()
    root.setLevel(level)
    logging.getLogger('aiohttp.access').setLevel(logging.WARNING)
    formatter = KoyebSafeFormatter()

    has_stream = any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in root.handlers
    )
    has_file = any(
        isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers
    )

    if not has_stream:
        sh = logging.StreamHandler(sys.stdout)
        sh.setLevel(level)
        sh.setFormatter(formatter)
        root.addHandler(sh)
    else:
        for h in root.handlers:
            if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler):
                h.setFormatter(formatter)
                h.setLevel(level)

    if not has_file:
        fh = KoyebRotatingFileHandler(
            filename=log_file,
            mode="a",
            maxBytes=MAX_LOG_BYTES,
            backupCount=MAX_LOG_BACKUPS,
            encoding="utf-8",
        )
        fh.setLevel(level)
        fh.setFormatter(formatter)
        root.addHandler(fh)
    else:
        for h in root.handlers:
            if isinstance(h, logging.handlers.RotatingFileHandler):
                h.setFormatter(formatter)

    for noisy in ("pyrogram", "pymongo", "motor", "imdbpy", "cinemagoer", "aiohttp.access", "httpx", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.ERROR)

    return root


# ---------------------------------------------------------------------------
# UI Styling & Colour-Button Helpers (NO BTN_ICONS / TEXT_EMOJIS / custom emoji)
# ---------------------------------------------------------------------------

_BTN_STYLE_CHECKED = False
_HAS_BTN_STYLE = False


def _supports_button_style() -> bool:
    global _BTN_STYLE_CHECKED, _HAS_BTN_STYLE
    if not _BTN_STYLE_CHECKED:
        _BTN_STYLE_CHECKED = True
        try:
            from pyrogram.types import InlineKeyboardButton
            _HAS_BTN_STYLE = "style" in inspect.signature(InlineKeyboardButton.__init__).parameters
        except Exception:
            _HAS_BTN_STYLE = False
    return _HAS_BTN_STYLE


def style_line(text: str, emoji: Optional[str] = None, smallcaps: bool = True) -> str:
    """Format a concise UI line with at most 1 short emoji and clean small-caps text."""
    clean = strip_emojis(text)
    body = to_smallcaps(clean) if smallcaps else clean
    if emoji and emoji in ALLOWED_EMOJIS:
        return f"{emoji} {body}"
    return body


def make_btn(
    text: str,
    *,
    callback_data: Optional[str] = None,
    url: Optional[str] = None,
    switch_inline_query_current_chat: Optional[str] = None,
    style: Optional[str] = None,
    smallcaps: bool = True,
):
    """Build an InlineKeyboardButton safely (colour button only; never icon_custom_emoji_id)."""
    from pyrogram.types import InlineKeyboardButton

    label = to_smallcaps(strip_emojis(text)) if smallcaps else strip_emojis(text)
    kwargs = {"text": label}
    if callback_data is not None:
        kwargs["callback_data"] = callback_data
    if url is not None:
        kwargs["url"] = url
    if switch_inline_query_current_chat is not None:
        kwargs["switch_inline_query_current_chat"] = switch_inline_query_current_chat
    if style and _supports_button_style():
        kwargs["style"] = style
    return InlineKeyboardButton(**kwargs)
