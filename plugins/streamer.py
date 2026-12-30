import asyncio
import html
import logging
import mimetypes
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

from aiohttp import ClientConnectionError, web
from pyrogram.errors import FileReferenceExpired, FloodWait
from pyrogram.file_id import FileId

from database.db_pool import db_pool, has_secondary_db
from plugins.core_cache import get_cached_file_meta, is_miss, set_cached_file_meta
from utils import temp
from database.ia_filterdb import get_file_details
from info import LOG_CHANNEL
from utils import get_size

logger = logging.getLogger(__name__)

mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/webm", ".webm")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("audio/aac", ".aac")

TG_CHUNK_SIZE = 1024 * 1024
HTTP_WRITE_CHUNK_SIZE = 1024 * 1024
CHUNK_READ_TIMEOUT = float(os.environ.get("STREAM_CHUNK_TIMEOUT", "25.0"))
CHUNK_WRITE_TIMEOUT = float(os.environ.get("STREAM_WRITE_TIMEOUT", "30.0"))
MAX_CONCURRENT_STREAMS = max(1, int(os.environ.get("MAX_CONCURRENT_STREAMS", "32")))
SEMAPHORE_WAIT_TIMEOUT = 3.0

_FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,256}$")
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$", re.IGNORECASE)

_START_TIME = time.monotonic()
_bot_client: Any = None
_stream_semaphore = asyncio.Semaphore(MAX_CONCURRENT_STREAMS)
_active_streams = 0


def set_bot_client(bot: Any) -> None:
    global _bot_client
    _bot_client = bot


def get_bot_client(request: Optional[web.Request] = None) -> Any:
    if request is not None:
        app_bot = request.app.get("bot")
        if app_bot is not None:
            return app_bot
    return _bot_client or getattr(temp, 'BOT', None)


def cors_headers() -> Dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
        "Access-Control-Allow-Headers": "Range, Content-Type, Accept, Origin",
        "Access-Control-Expose-Headers": "Content-Range, Content-Length, Accept-Ranges, Content-Disposition",
    }


class StreamHTTPError(Exception):
    def __init__(self, status: int, message: str, headers: Optional[Dict[str, str]] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.headers = headers or {}


def wants_html(request: web.Request) -> bool:
    path = request.path or ""
    if path.startswith(("/watch/", "/dl/")):
        return True
    if path == "/":
        accept = request.headers.get("Accept", "")
        return "application/json" not in accept.lower()
    return False


def make_error_response(
    request: web.Request,
    status: int,
    message: str,
    extra_headers: Optional[Dict[str, str]] = None,
) -> web.Response:
    headers = cors_headers()
    if extra_headers:
        headers.update(extra_headers)
    if wants_html(request):
        safe_msg = html.escape(message)
        body = (
            "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{status} - Error</title>"
            "<style>body{font-family:system-ui,-apple-system,sans-serif;background:#0f172a;color:#e2e8f0;"
            "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:1rem;}"
            ".card{max-width:460px;width:100%;background:#1e293b;border:1px solid #334155;border-radius:14px;"
            "padding:1.75rem;text-align:center;box-shadow:0 12px 30px rgba(0,0,0,.35);}"
            "h1{margin:0 0 .5rem;font-size:2rem;color:#f87171;}p{margin:0 0 1.25rem;color:#cbd5e1;}"
            "a{color:#38bdf8;text-decoration:none;font-weight:600;}</style></head><body>"
            f"<div class='card'><h1>{status}</h1><p>{safe_msg}</p><a href='/'>Back to Home</a></div>"
            "</body></html>"
        )
        return web.Response(status=status, text=body, content_type="text/html", headers=headers)
    return web.json_response({"error": message, "status": status}, status=status, headers=headers)


def parse_range_header(range_header: str, file_size: int) -> Tuple[int, int]:
    if file_size <= 0:
        raise StreamHTTPError(416, "Requested range not satisfiable", {"Content-Range": "bytes */0"})
    spec = range_header.strip()
    match = _RANGE_RE.match(spec)
    if not match:
        raise StreamHTTPError(
            416,
            "Invalid Range header",
            {"Content-Range": f"bytes */{file_size}"},
        )
    start_str, end_str = match.groups()
    if not start_str and not end_str:
        raise StreamHTTPError(
            416,
            "Empty Range header",
            {"Content-Range": f"bytes */{file_size}"},
        )
    if not start_str:
        suffix = int(end_str)
        if suffix <= 0:
            raise StreamHTTPError(
                416,
                "Invalid suffix range",
                {"Content-Range": f"bytes */{file_size}"},
            )
        start = max(0, file_size - suffix)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1
        if start >= file_size or start > end:
            raise StreamHTTPError(
                416,
                "Requested range not satisfiable",
                {"Content-Range": f"bytes */{file_size}"},
            )
        end = min(end, file_size - 1)
    return start, end


def _sanitize_filename(name: Optional[str], fallback: str = "media_file") -> str:
    cleaned = re.sub(r'[\r\n\x00-\x1f"\\/]+', "_", (name or "").strip())
    return cleaned or fallback


def _resolve_mime(mime_type: Optional[str], file_name: str) -> str:
    if mime_type and "/" in mime_type:
        return mime_type.strip()
    guessed, _ = mimetypes.guess_type(file_name)
    return guessed or "application/octet-stream"


async def resolve_media_metadata(file_id: str) -> Dict[str, Any]:
    if not file_id or not _FILE_ID_RE.match(file_id):
        raise StreamHTTPError(400, "Invalid file identifier")

    details = []
    cached = get_cached_file_meta(file_id)
    if not is_miss(cached):
        details = cached
    else:
        try:
            details = await asyncio.wait_for(get_file_details(file_id), timeout=6.0)
            set_cached_file_meta(file_id, details)
        except asyncio.TimeoutError:
            raise StreamHTTPError(503, "Database lookup timed out")
        except Exception as e:
            logger.warning(f"Database lookup error for {file_id}: {e}")

    if details:
        doc = details[0]
        raw_name = getattr(doc, "file_name", None) or "media_file"
        file_name = _sanitize_filename(raw_name)
        file_size = int(getattr(doc, "file_size", 0) or 0)
        mime_type = _resolve_mime(getattr(doc, "mime_type", None), file_name)
        file_type = getattr(doc, "file_type", None) or "document"
        return {
            "file_id": file_id,
            "file_name": file_name,
            "file_size": file_size,
            "mime_type": mime_type,
            "file_type": file_type,
        }

    try:
        decoded = FileId.decode(file_id)
    except Exception:
        decoded = None

    if decoded is None:
        raise StreamHTTPError(404, "File not found")

    raise StreamHTTPError(404, "File metadata not found in database")


async def _close_async_gen(gen: Any) -> None:
    if gen is not None and hasattr(gen, "aclose"):
        try:
            await gen.aclose()
        except Exception:
            pass


async def _iter_with_timeout(stream_gen: Any, timeout: float):
    iterator = stream_gen.__aiter__()
    while True:
        try:
            chunk = await asyncio.wait_for(iterator.__anext__(), timeout=timeout)
        except StopAsyncIteration:
            break
        yield chunk


async def _refresh_media_message(bot: Any, file_id: str):
    if not LOG_CHANNEL:
        return None
    try:
        return await bot.send_cached_media(chat_id=LOG_CHANNEL, file_id=file_id)
    except Exception as e:
        logger.warning(f"Unable to refresh file reference for {file_id}: {e}")
        return None


async def handle_stream_request(request: web.Request, as_attachment: bool = False) -> web.StreamResponse:
    global _active_streams
    file_id = request.match_info.get("file_id", "")
    meta = await resolve_media_metadata(file_id)

    bot = get_bot_client(request)
    if bot is None or not getattr(bot, "is_connected", True):
        raise StreamHTTPError(503, "Streaming service temporarily unavailable")

    file_size = meta["file_size"]
    if file_size <= 0:
        raise StreamHTTPError(404, "File has zero or unknown size")

    range_header = request.headers.get("Range")
    if range_header:
        start, end = parse_range_header(range_header, file_size)
        status = 206
    else:
        start, end = 0, file_size - 1
        status = 200

    content_length = end - start + 1
    disposition_type = "attachment" if as_attachment else "inline"
    safe_name = meta["file_name"]
    ascii_name = safe_name.encode("ascii", "ignore").decode("ascii") or "media_file"

    headers = cors_headers()
    headers.update(
        {
            "Accept-Ranges": "bytes",
            "Content-Type": meta["mime_type"],
            "Content-Length": str(content_length),
            "Content-Disposition": f'{disposition_type}; filename="{ascii_name}"',
            "Cache-Control": "public, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        }
    )
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    if request.method == "HEAD":
        resp = web.StreamResponse(status=status, headers=headers)
        await resp.prepare(request)
        await resp.write_eof()
        return resp

    try:
        await asyncio.wait_for(_stream_semaphore.acquire(), timeout=SEMAPHORE_WAIT_TIMEOUT)
    except asyncio.TimeoutError:
        raise StreamHTTPError(
            503,
            "Server busy, please retry shortly",
            {"Retry-After": "5"},
        )

    _active_streams += 1
    resp: Optional[web.StreamResponse] = None
    stream_gen = None
    refreshed_msg = None
    stream_target = file_id

    try:
        chunk_offset = start // TG_CHUNK_SIZE
        end_chunk = end // TG_CHUNK_SIZE
        chunk_limit = end_chunk - chunk_offset + 1
        first_chunk_skip = start - (chunk_offset * TG_CHUNK_SIZE)
        remaining = content_length

        for attempt in range(2):
            stream_gen = bot.stream_media(
                stream_target,
                limit=chunk_limit,
                offset=chunk_offset,
            )
            try:
                is_first = True
                async for raw_chunk in _iter_with_timeout(stream_gen, CHUNK_READ_TIMEOUT):
                    if not raw_chunk:
                        continue
                    data = raw_chunk[first_chunk_skip:] if is_first and first_chunk_skip else raw_chunk
                    is_first = False
                    if not data:
                        continue

                    if len(data) > remaining:
                        data = data[:remaining]

                    if resp is None:
                        resp = web.StreamResponse(status=status, headers=headers)
                        await resp.prepare(request)

                    view = memoryview(data)
                    for pos in range(0, len(view), HTTP_WRITE_CHUNK_SIZE):
                        part = bytes(view[pos : pos + HTTP_WRITE_CHUNK_SIZE])
                        await asyncio.wait_for(resp.write(part), timeout=CHUNK_WRITE_TIMEOUT)

                    remaining -= len(data)
                    if remaining <= 0:
                        break
                break
            except FloodWait as fw:
                await _close_async_gen(stream_gen)
                stream_gen = None
                wait_s = int(getattr(fw, "value", 5))
                if resp is None and attempt == 0 and wait_s <= 20:
                    await asyncio.sleep(wait_s)
                    continue
                if resp is None:
                    raise StreamHTTPError(503, "Telegram rate limit exceeded", {"Retry-After": str(wait_s)})
                break
            except FileReferenceExpired:
                await _close_async_gen(stream_gen)
                stream_gen = None
                if resp is None and attempt == 0:
                    refreshed_msg = await _refresh_media_message(bot, file_id)
                    if refreshed_msg is not None:
                        stream_target = refreshed_msg
                        continue
                if resp is None:
                    raise StreamHTTPError(503, "Media reference expired")
                break
            except asyncio.TimeoutError:
                if resp is None:
                    raise StreamHTTPError(503, "Media stream timed out")
                logger.warning(f"Stream chunk timeout for {file_id}")
                break
            except (ConnectionResetError, (ClientConnectionError, ConnectionResetError), asyncio.CancelledError):
                break
            except StreamHTTPError:
                raise
            except Exception as e:
                if resp is None:
                    logger.warning(f"Media stream start failed for {file_id}: {e}")
                    raise StreamHTTPError(503, "Unable to stream media from Telegram")
                logger.warning(f"Media stream interrupted for {file_id}: {e}")
                break

        if resp is None:
            raise StreamHTTPError(404, "No media bytes returned")

        try:
            await resp.write_eof()
        except Exception:
            pass
        return resp
    finally:
        await _close_async_gen(stream_gen)
        if refreshed_msg is not None:
            try:
                await refreshed_msg.delete()
            except Exception:
                pass
        _active_streams = max(0, _active_streams - 1)
        _stream_semaphore.release()


async def handle_watch_page(request: web.Request) -> web.Response:
    file_id = request.match_info.get("file_id", "")
    meta = await resolve_media_metadata(file_id)
    safe_name = html.escape(meta["file_name"])
    safe_size = html.escape(get_size(meta["file_size"]))
    safe_mime = html.escape(meta["mime_type"])
    safe_id = html.escape(file_id)

    is_audio = meta["mime_type"].startswith("audio/")
    player_tag = (
        f"<audio controls preload='metadata' style='width:100%' src='/stream/{safe_id}'></audio>"
        if is_audio
        else f"<video controls playsinline preload='metadata' style='width:100%;max-height:72vh;background:#000;border-radius:10px' src='/stream/{safe_id}'></video>"
    )

    page = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Watch - {safe_name}</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;background:#0b1120;color:#f1f5f9;"
        "margin:0;padding:1.25rem;display:flex;justify-content:center;}"
        ".wrap{max-width:920px;width:100%;background:#111827;border:1px solid #1f2937;border-radius:16px;"
        "padding:1.25rem;box-shadow:0 16px 40px rgba(0,0,0,.45);}"
        "h1{font-size:1.15rem;margin:0 0 .5rem;word-break:break-word;}"
        ".meta{color:#94a3b8;font-size:.9rem;margin-bottom:1rem;}"
        ".actions{display:flex;flex-wrap:wrap;gap:.75rem;margin-top:1rem;}"
        ".btn{display:inline-block;padding:.65rem 1.1rem;border-radius:10px;text-decoration:none;font-weight:600;}"
        ".primary{background:#2563eb;color:#fff;}.secondary{background:#1e293b;color:#e2e8f0;border:1px solid #334155;}"
        "</style></head><body><div class='wrap'>"
        f"<h1>{safe_name}</h1>"
        f"<div class='meta'>{safe_size} &middot; {safe_mime}</div>"
        f"{player_tag}"
        "<div class='actions'>"
        f"<a class='btn primary' href='/download/{safe_id}'>Direct Download</a>"
        f"<a class='btn secondary' href='/dl/{safe_id}'>Download Page</a>"
        "</div></div></body></html>"
    )
    return web.Response(text=page, content_type="text/html", headers=cors_headers())


async def handle_dl_page(request: web.Request) -> web.Response:
    file_id = request.match_info.get("file_id", "")
    meta = await resolve_media_metadata(file_id)
    safe_name = html.escape(meta["file_name"])
    safe_size = html.escape(get_size(meta["file_size"]))
    safe_mime = html.escape(meta["mime_type"])
    safe_id = html.escape(file_id)

    page = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Download - {safe_name}</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;background:#0b1120;color:#f1f5f9;"
        "margin:0;padding:1.25rem;display:flex;align-items:center;justify-content:center;min-height:100vh;}"
        ".card{max-width:540px;width:100%;background:#111827;border:1px solid #1f2937;border-radius:16px;"
        "padding:1.75rem;box-shadow:0 16px 40px rgba(0,0,0,.45);}"
        "h1{font-size:1.2rem;margin:0 0 .75rem;word-break:break-word;}"
        ".meta{color:#94a3b8;font-size:.92rem;margin-bottom:1.25rem;}"
        ".actions{display:flex;flex-wrap:wrap;gap:.75rem;}"
        ".btn{display:inline-block;padding:.75rem 1.25rem;border-radius:10px;text-decoration:none;font-weight:600;}"
        ".primary{background:#16a34a;color:#fff;}.secondary{background:#2563eb;color:#fff;}"
        "</style></head><body><div class='card'>"
        f"<h1>{safe_name}</h1>"
        f"<div class='meta'>Size: {safe_size}<br>Type: {safe_mime}</div>"
        "<div class='actions'>"
        f"<a class='btn primary' href='/download/{safe_id}'>Download File</a>"
        f"<a class='btn secondary' href='/watch/{safe_id}'>Watch Online</a>"
        "</div></div></body></html>"
    )
    return web.Response(text=page, content_type="text/html", headers=cors_headers())


async def handle_health(request: web.Request) -> web.Response:
    bot = get_bot_client(request)
    bot_connected = bool(bot is not None and getattr(bot, "is_connected", False))
    db_ok = False
    try:
        db_ok = await db_pool.ping("primary")
    except Exception:
        db_ok = False

    payload = {
        "status": "ok" if (bot_connected and db_ok) else "degraded",
        "bot_connected": bot_connected,
        "database_ok": db_ok,
        "secondary_db": has_secondary_db(),
        "active_streams": _active_streams,
        "max_streams": MAX_CONCURRENT_STREAMS,
        "uptime_seconds": round(time.monotonic() - _START_TIME, 2),
    }
    return web.json_response(payload, status=200, headers=cors_headers())


async def handle_root(request: web.Request) -> web.Response:
    if not wants_html(request):
        return web.json_response(
            {
                "service": "Samantha Media Bot",
                "status": "running",
                "endpoints": [
                    "/health",
                    "/stream/{file_id}",
                    "/download/{file_id}",
                    "/watch/{file_id}",
                    "/dl/{file_id}",
                ],
            },
            headers=cors_headers(),
        )
    page = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Samantha Media Server</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;background:#0b1120;color:#e2e8f0;"
        "margin:0;padding:1.5rem;display:flex;align-items:center;justify-content:center;min-height:100vh;}"
        ".card{max-width:520px;width:100%;background:#111827;border:1px solid #1f2937;border-radius:16px;"
        "padding:1.75rem;text-align:center;}h1{margin:0 0 .5rem;font-size:1.4rem;}"
        "p{color:#94a3b8;margin:0 0 1rem;}a{color:#38bdf8;text-decoration:none;}</style></head>"
        "<body><div class='card'><h1>Samantha Media Server</h1>"
        "<p>Streaming engine active.</p><a href='/health'>Health Check</a></div></body></html>"
    )
    return web.Response(text=page, content_type="text/html", headers=cors_headers())
