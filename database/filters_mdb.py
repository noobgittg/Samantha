"""Async per-group manual filters DB operations using shared db_pool Motor client."""

from __future__ import annotations

import asyncio
import logging
from typing import List, Optional, Tuple

from pyrogram import enums

from database.db_pool import db_pool
from info import COLLECTION_NAME
from plugins.core_cache import (
    get_cached_filter,
    invalidate_filter_cache,
    is_miss,
    set_cached_filter,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

_SYSTEM_COLLECTIONS = frozenset({
    "CONNECTION",
    "users",
    "groups",
    "admin_settings",
    "verify",
    "gfilters",
    COLLECTION_NAME,
})


def _mydb():
    return db_pool.get_primary_db()


async def add_filter(grp_id, text, reply_text, btn, file, alert) -> None:
    mycol = _mydb()[str(grp_id)]
    data = {
        "text": str(text),
        "reply": str(reply_text),
        "btn": str(btn),
        "file": str(file),
        "alert": str(alert),
    }

    try:
        await mycol.update_one({"text": str(text)}, {"$set": data}, upsert=True)
        invalidate_filter_cache(grp_id)
    except Exception:
        logger.exception("Some error occured!", exc_info=True)


async def find_filter(group_id, name) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    cache_key = f"{group_id}:item:{name}"
    cached = get_cached_filter(cache_key)
    if not is_miss(cached):
        return cached

    mycol = _mydb()[str(group_id)]
    try:
        doc = await mycol.find_one({"text": name})
        if not doc:
            res = (None, None, None, None)
        else:
            res = (
                doc.get("reply"),
                doc.get("btn"),
                doc.get("alert"),
                doc.get("file"),
            )
        set_cached_filter(cache_key, res)
        return res
    except Exception:
        return None, None, None, None


async def get_filters(group_id) -> List[str]:
    cache_key = f"{group_id}:list"
    cached = get_cached_filter(cache_key)
    if not is_miss(cached):
        return list(cached)

    mycol = _mydb()[str(group_id)]
    texts: List[str] = []
    try:
        docs = await mycol.find({}, {"text": 1, "_id": 0}).to_list(length=None)
        texts = [doc["text"] for doc in docs if "text" in doc]
        set_cached_filter(cache_key, texts)
    except Exception:
        pass
    return list(texts)


async def delete_filter(message, text, group_id) -> None:
    mycol = _mydb()[str(group_id)]
    myquery = {"text": text}
    count = await mycol.count_documents(myquery, limit=1)
    if count >= 1:
        await mycol.delete_one(myquery)
        invalidate_filter_cache(group_id)
        await message.reply_text(
            f"'`{text}`'  deleted. I'll not respond to that filter anymore.",
            quote=True,
            parse_mode=enums.ParseMode.MARKDOWN,
        )
    else:
        await message.reply_text("Couldn't find that filter!", quote=True)


async def del_all(message, group_id, title) -> None:
    mydb = _mydb()
    collections = await mydb.list_collection_names()
    if str(group_id) not in collections:
        await message.edit_text(f"Nothing to remove in {title}!")
        return

    mycol = mydb[str(group_id)]
    try:
        await mycol.drop()
        invalidate_filter_cache(group_id)
        await message.edit_text(f"All filters from {title} has been removed")
    except Exception:
        await message.edit_text("Couldn't remove all filters from group!")


async def count_filters(group_id):
    mycol = _mydb()[str(group_id)]
    count = await mycol.count_documents({})
    return False if count == 0 else count


async def filter_stats():
    mydb = _mydb()
    collections = await mydb.list_collection_names()
    filter_cols = [c for c in collections if c not in _SYSTEM_COLLECTIONS]

    if not filter_cols:
        return 0, 0

    counts = await asyncio.gather(
        *(mydb[c].count_documents({}) for c in filter_cols),
        return_exceptions=True,
    )
    totalcount = sum(c for c in counts if isinstance(c, int))
    return len(filter_cols), totalcount
