"""Unified cached web server + Range 206 streaming + security headers + health API."""

import logging
import os
import time
from typing import Callable

from aiohttp import web as webserver
from jinja2 import Environment, FileSystemLoader, select_autoescape

from database.db_pool import db_pool, has_secondary_db
from plugins.core_cache import (
    compute_etag,
    get_cache_stats,
    get_cached_html,
    set_cached_html,
)
from plugins.streamer import (
    StreamHTTPError,
    cors_headers,
    handle_stream_request,
    resolve_media_metadata,
    set_bot_client,
)
from utils import get_size, temp

logger = logging.getLogger(__name__)
routes = webserver.RouteTableDef()

_START_TIME = time.monotonic()
_TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
_JINJA = Environment(
    loader=FileSystemLoader(_TEMPLATE_DIR),
    autoescape=select_autoescape(["html", "xml"]),
)

_SEC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
}


def _get_memory_mb() -> float:
    try:
        import psutil
        return round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)
    except Exception:
        return 0.0


def _serve_cached_html(request: webserver.Request, cache_key: str, render_fn: Callable[[], str], max_age: int = 120):
    cached = get_cached_html(cache_key)
    if cached:
        body, etag, last_mod, _ts = cached
    else:
        body = render_fn().encode("utf-8")
        body, etag, last_mod, _ts = set_cached_html(cache_key, body)
    headers = {
        **cors_headers(),
        **_SEC_HEADERS,
        "ETag": etag,
        "Last-Modified": last_mod,
        "Cache-Control": f"public, max-age={max_age}",
    }
    if request.headers.get("If-None-Match") == etag:
        return webserver.Response(status=304, headers=headers)
    return webserver.Response(body=body, content_type="text/html", headers=headers)


@webserver.middleware
async def error_security_middleware(request: webserver.Request, handler):
    try:
        resp = await handler(request)
        for k, v in cors_headers().items():
            resp.headers.setdefault(k, v)
        for k, v in _SEC_HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp
    except StreamHTTPError as exc:
        return webserver.json_response(
            {"ok": False, "error": exc.message},
            status=exc.status,
            headers={**cors_headers(), **_SEC_HEADERS, **exc.headers},
        )
    except webserver.HTTPException as exc:
        return webserver.json_response(
            {"ok": False, "error": exc.reason},
            status=exc.status,
            headers={**cors_headers(), **_SEC_HEADERS},
        )
    except Exception as exc:
        logger.error(f"❌ ᴡᴇʙ ʜᴀɴᴅʟᴇʀ ᴇʀʀᴏʀ | path={request.path} err={type(exc).__name__}")
        return webserver.json_response(
            {"ok": False, "error": "Service temporarily unavailable"},
            status=503,
            headers={**cors_headers(), **_SEC_HEADERS},
        )


@routes.options("/{tail:.*}")
async def options_route_handler(request: webserver.Request):
    return webserver.Response(status=204, headers={**cors_headers(), **_SEC_HEADERS})


@routes.get("/", allow_head=True)
async def root_route_handler(request: webserver.Request):
    if "application/json" in (request.headers.get("Accept") or "").lower():
        return webserver.json_response(
            {
                "ok": True,
                "service": temp.B_NAME or "Samantha",
                "endpoints": ["/health", "/watch/{file_id}", "/dl/{file_id}", "/stream/{file_id}", "/download/{file_id}", "/api/file/{file_id}"],
            },
            headers={**cors_headers(), **_SEC_HEADERS, "Cache-Control": "no-cache"},
        )
    return _serve_cached_html(
        request,
        f"home:{temp.B_NAME or 'Samantha'}",
        lambda: _JINJA.get_template("index.html").render(bot_name=temp.B_NAME or "Samantha"),
        max_age=180,
    )


@routes.get("/health", allow_head=True)
async def health_route_handler(request: webserver.Request):
    t0 = time.perf_counter()
    db_ok = await db_pool.ping("primary")
    ping_ms = round((time.perf_counter() - t0) * 1000, 2)
    bot = request.app.get("bot") or getattr(temp, "BOT", None)
    return webserver.json_response(
        {
            "ok": True,
            "status": "ok" if db_ok else "degraded",
            "db_ok": db_ok,
            "secondary_db": has_secondary_db(),
            "bot_connected": bool(bot and getattr(bot, "is_connected", False)),
            "ping_ms": ping_ms,
            "memory_mb": _get_memory_mb(),
            "uptime_seconds": round(time.monotonic() - _START_TIME, 2),
            "cache": get_cache_stats(),
        },
        headers={**cors_headers(), **_SEC_HEADERS, "Cache-Control": "no-store"},
    )


@routes.get("/api/file/{file_id}", allow_head=True)
async def api_file_handler(request: webserver.Request):
    fid = request.match_info.get("file_id", "")
    meta = await resolve_media_metadata(fid)
    return webserver.json_response(
        {"ok": True, **meta, "human_size": get_size(meta["file_size"])},
        headers={**cors_headers(), **_SEC_HEADERS, "Cache-Control": "public, max-age=120"},
    )


@routes.get("/watch/{file_id}", allow_head=True)
async def watch_route_handler(request: webserver.Request):
    fid = request.match_info.get("file_id", "")
    meta = await resolve_media_metadata(fid)
    host = request.host or "localhost"
    stream_url = f"/stream/{fid}"
    return _serve_cached_html(
        request,
        f"watch:{fid}:{host}",
        lambda: _JINJA.get_template("watch.html").render(
            file_name=meta["file_name"],
            file_size=get_size(meta["file_size"]),
            mime_type=meta["mime_type"],
            stream_url=stream_url,
            download_url=f"/download/{fid}",
            dl_page_url=f"/dl/{fid}",
            abs_stream_url=f"{host}{stream_url}",
        ),
        max_age=300,
    )


@routes.get("/dl/{file_id}", allow_head=True)
async def dl_route_handler(request: webserver.Request):
    fid = request.match_info.get("file_id", "")
    meta = await resolve_media_metadata(fid)
    return _serve_cached_html(
        request,
        f"dl:{fid}",
        lambda: _JINJA.get_template("dl.html").render(
            file_name=meta["file_name"],
            file_size=get_size(meta["file_size"]),
            mime_type=meta["mime_type"],
            download_url=f"/download/{fid}",
            watch_url=f"/watch/{fid}",
        ),
        max_age=300,
    )


@routes.get("/stream/{file_id}", allow_head=True)
async def stream_route_handler(request: webserver.Request):
    return await handle_stream_request(request, as_attachment=False)


@routes.get("/download/{file_id}", allow_head=True)
async def download_route_handler(request: webserver.Request):
    return await handle_stream_request(request, as_attachment=True)


async def bot_run(bot=None):
    if bot is not None:
        set_bot_client(bot)
    app = webserver.Application(
        client_max_size=30_000_000,
        middlewares=[error_security_middleware],
    )
    if bot is not None:
        app["bot"] = bot
    app.add_routes(routes)
    return app
