"""Async global filters DB operations using shared db_pool Motor clients & optional secondary DB."""

from __future__ import annotations

import asyncio
import logging
from typing import List, Optional, Tuple

from pyrogram import enums

from database.db_pool import db_pool
from info import COLLECTION_NAME, DATABASE_URI
from plugins.core_cache import (
    get_cached_gfilter,
    invalidate_gfilter_cache,
    is_miss,
    set_cached_gfilter,
)
from sample_info import tempDict

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)

_SYSTEM_COLLECTIONS = frozenset({
    "CONNECTION",
    "users",
    "groups",
    "admin_settings",
    "verify",
    COLLECTION_NAME,
})


def _mydb():
    return db_pool.get_primary_db()


def _mydb2():
    return db_pool.get_secondary_db()


async def add_gfilter(gfilters, text, reply_text, btn, file, alert) -> None:
    mydb = _mydb()
    mydb2 = _mydb2()
    if mydb2 is not None and tempDict.get("indexDB") != DATABASE_URI:
        mycol = mydb2[str(gfilters)]
    else:
        mycol = mydb[str(gfilters)]

    data = {
        "text": str(text),
        "reply": str(reply_text),
        "btn": str(btn),
        "file": str(file),
        "alert": str(alert),
    }

    try:
        await mycol.update_one({"text": str(text)}, {"$set": data}, upsert=True)
        invalidate_gfilter_cache()
    except Exception:
        logger.exception("Some error occured!", exc_info=True)


async def find_gfilter(gfilters, name) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    cache_key = f"{gfilters}:item:{name}"
    cached = get_cached_gfilter(cache_key)
    if not is_miss(cached):
        return cached

    mydb = _mydb()
    mydb2 = _mydb2()
    mycol = mydb[str(gfilters)]

    try:
        doc = await mycol.find_one({"text": name})
        if doc is None and mydb2 is not None:
            doc = await mydb2[str(gfilters)].find_one({"text": name})

        if not doc:
            res = (None, None, None, None)
        else:
            res = (
                doc.get("reply"),
                doc.get("btn"),
                doc.get("alert"),
                doc.get("file"),
            )
        set_cached_gfilter(cache_key, res)
        return res
    except Exception:
        return None, None, None, None


async def get_gfilters(gfilters) -> List[str]:
    cache_key = f"{gfilters}:list"
    cached = get_cached_gfilter(cache_key)
    if not is_miss(cached):
        return list(cached)

    mydb = _mydb()
    mydb2 = _mydb2()
    mycol = mydb[str(gfilters)]

    texts: List[str] = []
    if mydb2 is not None:
        mycol2 = mydb2[str(gfilters)]
        docs1, docs2 = await asyncio.gather(
            mycol.find({}, {"text": 1, "_id": 0}).to_list(length=None),
            mycol2.find({}, {"text": 1, "_id": 0}).to_list(length=None),
            return_exceptions=True,
        )
        if not isinstance(docs1, Exception):
            texts.extend(doc["text"] for doc in docs1 if "text" in doc)
        if not isinstance(docs2, Exception):
            texts.extend(doc["text"] for doc in docs2 if "text" in doc)
    else:
        try:
            docs1 = await mycol.find({}, {"text": 1, "_id": 0}).to_list(length=None)
            texts.extend(doc["text"] for doc in docs1 if "text" in doc)
        except Exception:
            pass

    set_cached_gfilter(cache_key, texts)
    return list(texts)


async def delete_gfilter(message, text, gfilters) -> None:
    mydb = _mydb()
    mydb2 = _mydb2()
    mycol = mydb[str(gfilters)]
    myquery = {"text": text}

    if mydb2 is not None:
        mycol2 = mydb2[str(gfilters)]
        query, query2 = await asyncio.gather(
            mycol.count_documents(myquery, limit=1),
            mycol2.count_documents(myquery, limit=1),
        )
    else:
        mycol2 = None
        query = await mycol.count_documents(myquery, limit=1)
        query2 = 0

    if query >= 1:
        await mycol.delete_one(myquery)
        invalidate_gfilter_cache()
        await message.reply_text(
            f"'`{text}`'  deleted. I'll not respond to that gfilter anymore.",
            quote=True,
            parse_mode=enums.ParseMode.MARKDOWN,
        )
    elif query2 >= 1 and mycol2 is not None:
        await mycol2.delete_one(myquery)
        invalidate_gfilter_cache()
        await message.reply_text(
            f"'`{text}`'  deleted. I'll not respond to that gfilter anymore.",
            quote=True,
            parse_mode=enums.ParseMode.MARKDOWN,
        )
    else:
        await message.reply_text("Couldn't find that gfilter!", quote=True)


async def del_allg(message, gfilters) -> None:
    mydb = _mydb()
    mydb2 = _mydb2()

    if mydb2 is not None:
        cols1, cols2 = await asyncio.gather(
            mydb.list_collection_names(),
            mydb2.list_collection_names(),
        )
    else:
        cols1 = await mydb.list_collection_names()
        cols2 = []

    in_primary = str(gfilters) in cols1
    in_secondary = str(gfilters) in cols2
    if not in_primary and not in_secondary:
        await message.edit_text("Nothing to remove !")
        return

    try:
        drops = []
        if in_primary:
            drops.append(mydb[str(gfilters)].drop())
        if in_secondary and mydb2 is not None:
            drops.append(mydb2[str(gfilters)].drop())
        if drops:
            await asyncio.gather(*drops)
        invalidate_gfilter_cache()
        await message.edit_text("All gfilters has been removed !")
    except Exception:
        await message.edit_text("Couldn't remove all gfilters !")


async def count_gfilters(gfilters):
    mydb = _mydb()
    mydb2 = _mydb2()
    mycol = mydb[str(gfilters)]

    if mydb2 is not None:
        c1, c2 = await asyncio.gather(
            mycol.count_documents({}),
            mydb2[str(gfilters)].count_documents({}),
        )
        count = c1 + c2
    else:
        count = await mycol.count_documents({})
    return False if count == 0 else count


async def gfilter_stats():
    mydb = _mydb()
    mydb2 = _mydb2()

    if mydb2 is not None:
        collections, collections2 = await asyncio.gather(
            mydb.list_collection_names(),
            mydb2.list_collection_names(),
        )
    else:
        collections = await mydb.list_collection_names()
        collections2 = []

    cols1 = [c for c in collections if c not in _SYSTEM_COLLECTIONS]
    cols2 = [c for c in collections2 if c not in _SYSTEM_COLLECTIONS]

    coros = [mydb[c].count_documents({}) for c in cols1]
    if mydb2 is not None:
        coros.extend(mydb2[c].count_documents({}) for c in cols2)

    counts = await asyncio.gather(*coros, return_exceptions=True) if coros else []
    totalcount = sum(c for c in counts if isinstance(c, int))
    totalcollections = len(cols1) + len(cols2)
    return totalcollections, totalcount
