from __future__ import annotations
import asyncio
import base64
import logging
import re
from struct import pack
from typing import Any, List, Optional, Tuple

from marshmallow.exceptions import ValidationError
from pymongo.errors import DuplicateKeyError
from pyrogram.file_id import FileId
from umongo import Document, Instance, fields

from database.db_pool import db_pool
from info import COLLECTION_NAME, DATABASE_URI, SECONDDB_URI, USE_CAPTION_FILTER
from plugins.core_cache import (
    build_search_pattern,
    cache_get,
    cache_set,
    compile_search_regex,
    db_stats_cache,
    get_cached_file_meta,
    get_cached_search,
    invalidate_file_cache,
    is_miss,
    set_cached_file_meta,
    set_cached_search,
)
from sample_info import tempDict

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

saveMedia = None
_writes_since_check = 0
_CHECK_EVERY_N_WRITES = 50

_db_monitor_event: Optional[asyncio.Event] = None
_db_monitor_event_loop: Optional[asyncio.AbstractEventLoop] = None


def get_db_monitor_event() -> asyncio.Event:
    global _db_monitor_event, _db_monitor_event_loop
    loop = asyncio.get_running_loop()
    if _db_monitor_event is None or _db_monitor_event_loop is not loop:
        _db_monitor_event = asyncio.Event()
        _db_monitor_event_loop = loop
    return _db_monitor_event


def trigger_db_monitor() -> None:
    try:
        ev = get_db_monitor_event()
        ev.set()
    except RuntimeError:
        pass


# Primary Database (shared pool)
client = db_pool.get_primary_client()
db = db_pool.get_primary_db()
instance = Instance.from_db(db)


@instance.register
class Media(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)

    class Meta:
        indexes = ("$file_name",)
        collection_name = COLLECTION_NAME


# Optional Secondary Database (only initialized if SECONDDB_URI is configured)
if db_pool.has_secondary():
    client2 = db_pool.get_secondary_client()
    db2 = db_pool.get_secondary_db()
    instance2 = Instance.from_db(db2)

    @instance2.register
    class Media2(Document):
        file_id = fields.StrField(attribute="_id")
        file_ref = fields.StrField(allow_none=True)
        file_name = fields.StrField(required=True)
        file_size = fields.IntField(required=True)
        file_type = fields.StrField(allow_none=True)
        mime_type = fields.StrField(allow_none=True)
        caption = fields.StrField(allow_none=True)

        class Meta:
            indexes = ("$file_name",)
            collection_name = COLLECTION_NAME
else:
    client2 = None
    db2 = None
    instance2 = None
    Media2 = None


def has_secondary_db() -> bool:
    return Media2 is not None and db2 is not None and db_pool.has_secondary()


async def _ensure_media_indexes() -> None:
    await Media.ensure_indexes()
    if Media2 is not None:
        await Media2.ensure_indexes()


def _on_pool_reconnect(secondary: bool) -> None:
    global client, db, client2, db2
    if secondary:
        client2 = db_pool.get_secondary_client()
        db2 = db_pool.get_secondary_db()
    else:
        client = db_pool.get_primary_client()
        db = db_pool.get_primary_db()


db_pool.register_index_hook(_ensure_media_indexes)
db_pool.register_reconnect_hook(_on_pool_reconnect)


async def choose_mediaDB() -> None:
    """Smart Dual-DB selector; always uses primary when secondary is not configured."""
    global saveMedia
    if not has_secondary_db() or tempDict.get("indexDB") == DATABASE_URI:
        tempDict["indexDB"] = DATABASE_URI
        saveMedia = Media
        logger.info("Active DB: Primary (Media)")
    else:
        saveMedia = Media2
        logger.info("Active DB: Secondary (Media2)")


async def save_file(media) -> Tuple[bool, int]:
    """Save file metadata to active database & invalidate search/file caches."""
    global saveMedia, _writes_since_check
    if saveMedia is None:
        await choose_mediaDB()

    if has_secondary_db():
        _writes_since_check += 1
        if _writes_since_check >= _CHECK_EVERY_N_WRITES:
            _writes_since_check = 0
            trigger_db_monitor()

    file_id, file_ref = unpack_new_file_id(media.file_id)
    file_name = re.sub(r"(_|\-|\.|\+)", " ", str(media.file_name))

    try:
        if has_secondary_db() and Media2 is not None:
            c1, c2 = await asyncio.gather(
                Media.count_documents({"file_id": file_id}, limit=1),
                Media2.count_documents({"file_id": file_id}, limit=1),
            )
            exists = bool(c1 or c2)
        else:
            exists = bool(await Media.count_documents({"file_id": file_id}, limit=1))

        if exists:
            logger.warning(f"{getattr(media, 'file_name', 'no_file')} already exists in DB.")
            return False, 0

        target_cls = saveMedia or Media
        file_doc = target_cls(
            file_id=file_id,
            file_ref=file_ref,
            file_name=file_name,
            file_size=media.file_size,
            file_type=media.file_type,
            mime_type=media.mime_type,
            caption=media.caption.html if media.caption else None,
        )
    except ValidationError:
        logger.exception("Validation error saving file to database")
        return False, 2

    try:
        await file_doc.commit()
        invalidate_file_cache(file_id)
        logger.info(f"Saved {getattr(media, 'file_name', 'no_file')} successfully")
        return True, 1
    except DuplicateKeyError:
        logger.warning(f"{getattr(media, 'file_name', 'no_file')} already exists")
        return False, 0


async def get_search_result(
    query: str,
    file_type: Optional[str] = None,
    max_results: int = 10,
    offset: int = 0,
    filter: bool = False,
):
    cache_key = f"{query}:{file_type}:{max_results}:{offset}"
    cached = get_cached_search(cache_key)
    if not is_miss(cached):
        return cached

    raw_pattern = build_search_pattern(query)
    regex = compile_search_regex(raw_pattern)
    if regex is None:
        return [], "", 0

    if USE_CAPTION_FILTER:
        filter_query: dict = {"$or": [{"file_name": regex}, {"caption": regex}]}
    else:
        filter_query = {"file_name": regex}

    if file_type:
        filter_query["file_type"] = file_type

    if max_results % 2 != 0:
        max_results += 1

    if has_secondary_db() and Media2 is not None:
        count1, count2 = await asyncio.gather(
            Media.count_documents(filter_query),
            Media2.count_documents(filter_query),
        )
        total_results = count1 + count2
        fileList2 = await (
            Media2.find(filter_query)
            .sort("$natural", -1)
            .skip(offset)
            .limit(max_results)
            .to_list(length=max_results)
        )
        if len(fileList2) < max_results:
            next_offset = offset + len(fileList2)
            remaining = max_results - len(fileList2)
            cursor_skip = max(0, next_offset - count2)
            fileList1 = await (
                Media.find(filter_query)
                .sort("$natural", -1)
                .skip(cursor_skip)
                .limit(remaining)
                .to_list(length=remaining)
            )
            files = fileList2 + fileList1
            next_offset = next_offset + len(fileList1)
        else:
            files = fileList2
            next_offset = offset + max_results
    else:
        total_results, files = await asyncio.gather(
            Media.count_documents(filter_query),
            Media.find(filter_query)
            .sort("$natural", -1)
            .skip(offset)
            .limit(max_results)
            .to_list(length=max_results),
        )
        next_offset = offset + len(files)

    if next_offset >= total_results:
        next_offset = ""

    result = (files, next_offset, total_results)
    set_cached_search(cache_key, result)
    return result



# T below 👇 


async def get_search_results(
    query: str,
    file_type: Optional[str] = None,
    max_results: int = 10,
    offset: int = 0,
    filter: bool = False,
):
    cache_key = f"{query}:{file_type}:{max_results}:{offset}"
    cached = get_cached_search(cache_key)
    if not is_miss(cached):
        return cached

    regex = compile_search_regex(build_search_pattern(query))
    if regex is None:
        return [], "", 0

    filter_query = {
        "$or": [
            {"file_name": regex},
            {"caption": regex},
        ]
    } if USE_CAPTION_FILTER else {"file_name": regex}

    if file_type:
        filter_query["file_type"] = file_type

    max_results = max(2, max_results + (max_results % 2))
    offset = max(0, offset)

    if has_secondary_db() and Media2 is not None:
        count1, count2 = await asyncio.gather(
            Media.count_documents(filter_query),
            Media2.count_documents(filter_query),
        )

        total_results = count1 + count2

        if offset >= total_results:
            return [], "", total_results

        skip2 = min(offset, count2)
        files = await (
            Media2.find(filter_query)
            .sort("$natural", -1)
            .skip(skip2)
            .limit(max_results)
            .to_list(length=max_results)
        )

        remaining = max_results - len(files)

        if remaining and offset + len(files) > count2:
            skip1 = max(0, offset - count2)
            extra = await (
                Media.find(filter_query)
                .sort("$natural", -1)
                .skip(skip1)
                .limit(remaining)
                .to_list(length=remaining)
            )
            files.extend(extra)

    else:
        total_results, files = await asyncio.gather(
            Media.count_documents(filter_query),
            Media.find(filter_query)
            .sort("$natural", -1)
            .skip(offset)
            .limit(max_results)
            .to_list(length=max_results),
        )

    next_offset = offset + len(files)
    next_offset = next_offset if next_offset < total_results else ""

    result = (files, next_offset, total_results)
    set_cached_search(cache_key, result)
    return result

async def get_bad_files(query: str, file_type: Optional[str] = None, filter: bool = False):
    raw_pattern = build_search_pattern(query)
    regex = compile_search_regex(raw_pattern)
    if regex is None:
        return [], 0

    if USE_CAPTION_FILTER:
        filter_query: dict = {"$or": [{"file_name": regex}, {"caption": regex}]}
    else:
        filter_query = {"file_name": regex}

    if file_type:
        filter_query["file_type"] = file_type

    if has_secondary_db() and Media2 is not None:
        files2, files1 = await asyncio.gather(
            Media2.find(filter_query).sort("$natural", -1).to_list(length=None),
            Media.find(filter_query).sort("$natural", -1).to_list(length=None),
        )
        files = files2 + files1
    else:
        files = await Media.find(filter_query).sort("$natural", -1).to_list(length=None)

    return files, len(files)


async def get_file_details(query: str):
    cached = get_cached_file_meta(query)
    if not is_miss(cached):
        return cached

    filter_query = {"file_id": query}
    filedetails = await Media.find(filter_query).to_list(length=1)
    if not filedetails and has_secondary_db() and Media2 is not None:
        filedetails = await Media2.find(filter_query).to_list(length=1)

    if filedetails:
        set_cached_file_meta(query, filedetails)

    return filedetails


def encode_file_id(s: bytes) -> str:
    r = b""
    n = 0

    for i in s + bytes([22]) + bytes([4]):
        if i == 0:
            n += 1
        else:
            if n:
                r += b"\x00" + bytes([n])
                n = 0
            r += bytes([i])

    return base64.urlsafe_b64encode(r).decode().rstrip("=")


def encode_file_ref(file_ref: bytes) -> str:
    return base64.urlsafe_b64encode(file_ref).decode().rstrip("=")


def unpack_new_file_id(new_file_id):
    decoded = FileId.decode(new_file_id)
    file_id = encode_file_id(
        pack(
            "<iiqq",
            int(decoded.file_type),
            decoded.dc_id,
            decoded.media_id,
            decoded.access_hash,
        )
    )
    file_ref = encode_file_ref(decoded.file_reference)
    return file_id, file_ref


DB_LIMIT_MB = 512
SWITCH_THRESHOLD_MB = 200
RETURN_THRESHOLD_MB = 250


async def get_db_free_space(force: bool = False) -> float:
    if not force:
        cached = cache_get(db_stats_cache, "free_mb", "db_stats")
        if not is_miss(cached):
            return cached
    try:
        primary = db_pool.get_primary_db()
        stats = await primary.command("dbStats")
        used_mb = (stats["dataSize"] + stats["indexSize"]) / (1024 * 1024)
        free_mb = round(DB_LIMIT_MB - used_mb, 2)
        cache_set(db_stats_cache, "free_mb", free_mb)
        return free_mb
    except Exception as e:
        logger.error(f"Failed to check DB space: {e}")
        return 0


async def auto_switch_db(force: bool = False) -> float:
    global saveMedia
    try:
        free_mb = await get_db_free_space(force=force)

        if not has_secondary_db() or Media2 is None:
            tempDict["indexDB"] = DATABASE_URI
            saveMedia = Media
            return free_mb

        if free_mb <= SWITCH_THRESHOLD_MB and tempDict.get("indexDB") == DATABASE_URI:
            tempDict["indexDB"] = SECONDDB_URI
            saveMedia = Media2
            logger.warning(f"DB switched -> Secondary (free space: {free_mb} MB)")
        elif free_mb >= RETURN_THRESHOLD_MB and tempDict.get("indexDB") == SECONDDB_URI:
            tempDict["indexDB"] = DATABASE_URI
            saveMedia = Media
            logger.info(f"DB switched -> Primary (free space: {free_mb} MB)")
        elif saveMedia is None:
            saveMedia = Media if tempDict.get("indexDB") == DATABASE_URI else Media2

        return free_mb
    except Exception as e:
        logger.error(f"DB switch error: {e}")
        return 0


async def get_media_stats() -> dict:
    """Concurrently fetch file counts and DB sizes across primary and optional secondary DB."""
    primary = db_pool.get_primary_db()
    if has_secondary_db() and Media2 is not None:
        sec = db_pool.get_secondary_db()
        filesp, totalsec, stats1, stats2 = await asyncio.gather(
            Media.count_documents({}),
            Media2.count_documents({}),
            primary.command("dbStats"),
            sec.command("dbStats"),
        )
        used2 = (stats2["dataSize"] + stats2["indexSize"]) / (1024 * 1024)
        free2 = 512 - used2
    else:
        filesp, stats1 = await asyncio.gather(
            Media.count_documents({}),
            primary.command("dbStats"),
        )
        totalsec = 0
        used2 = 0.0
        free2 = 0.0

    used1 = (stats1["dataSize"] + stats1["indexSize"]) / (1024 * 1024)
    free1 = 512 - used1
    return {
        "primary_files": int(filesp),
        "secondary_files": int(totalsec),
        "total_files": int(filesp) + int(totalsec),
        "primary_used_mb": round(used1, 2),
        "primary_free_mb": round(free1, 2),
        "secondary_used_mb": round(used2, 2),
        "secondary_free_mb": round(free2, 2),
    }


async def clear_cache() -> None:
    invalidate_file_cache()
    logger.info("Media & search cache cleared")
