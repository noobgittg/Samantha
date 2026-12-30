"""Async group connection management using shared db_pool Motor client."""

from __future__ import annotations

import logging
from typing import List, Optional

from database.db_pool import db_pool
from plugins.core_cache import (
    get_cached_connection,
    invalidate_connection_cache,
    is_miss,
    set_cached_connection,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.ERROR)


def _col():
    return db_pool.get_collection("CONNECTION")


async def add_connection(group_id, user_id) -> bool:
    col = _col()
    query = await col.find_one(
        {"_id": user_id},
        {"_id": 0, "active_group": 0},
    )
    if query is not None:
        group_ids = [x["group_id"] for x in query.get("group_details", [])]
        if group_id in group_ids:
            return False

    group_details = {"group_id": group_id}
    data = {
        "_id": user_id,
        "group_details": [group_details],
        "active_group": group_id,
    }

    if await col.count_documents({"_id": user_id}, limit=1) == 0:
        try:
            await col.insert_one(data)
            invalidate_connection_cache(user_id)
            return True
        except Exception:
            logger.exception("Some error occurred!", exc_info=True)
            return False
    else:
        try:
            await col.update_one(
                {"_id": user_id},
                {
                    "$push": {"group_details": group_details},
                    "$set": {"active_group": group_id},
                },
            )
            invalidate_connection_cache(user_id)
            return True
        except Exception:
            logger.exception("Some error occurred!", exc_info=True)
            return False


async def active_connection(user_id) -> Optional[int]:
    cache_key = f"{user_id}:active"
    cached = get_cached_connection(cache_key)
    if not is_miss(cached):
        return cached

    col = _col()
    query = await col.find_one(
        {"_id": user_id},
        {"_id": 0, "group_details": 0},
    )
    if not query:
        set_cached_connection(cache_key, None)
        return None

    group_id = query.get("active_group")
    res = int(group_id) if group_id is not None else None
    set_cached_connection(cache_key, res)
    return res


async def all_connections(user_id) -> Optional[List]:
    cache_key = f"{user_id}:all"
    cached = get_cached_connection(cache_key)
    if not is_miss(cached):
        return list(cached) if cached is not None else None

    col = _col()
    query = await col.find_one(
        {"_id": user_id},
        {"_id": 0, "active_group": 0},
    )
    if query is not None:
        res = [x["group_id"] for x in query.get("group_details", [])]
        set_cached_connection(cache_key, res)
        return list(res)
    set_cached_connection(cache_key, None)
    return None


async def if_active(user_id, group_id) -> bool:
    active_gid = await active_connection(user_id)
    if active_gid is not None:
        return str(active_gid) == str(group_id)
    return False


async def make_active(user_id, group_id) -> bool:
    col = _col()
    update = await col.update_one(
        {"_id": user_id},
        {"$set": {"active_group": group_id}},
    )
    invalidate_connection_cache(user_id)
    return update.modified_count != 0


async def make_inactive(user_id) -> bool:
    col = _col()
    update = await col.update_one(
        {"_id": user_id},
        {"$set": {"active_group": None}},
    )
    invalidate_connection_cache(user_id)
    return update.modified_count != 0


async def delete_connection(user_id, group_id) -> bool:
    col = _col()
    try:
        update = await col.update_one(
            {"_id": user_id},
            {"$pull": {"group_details": {"group_id": group_id}}},
        )
        if update.modified_count == 0:
            return False

        query = await col.find_one({"_id": user_id}, {"_id": 0})
        if query and len(query.get("group_details", [])) >= 1:
            if query.get("active_group") == group_id:
                prvs_group_id = query["group_details"][-1]["group_id"]
                await col.update_one(
                    {"_id": user_id},
                    {"$set": {"active_group": prvs_group_id}},
                )
        else:
            await col.update_one(
                {"_id": user_id},
                {"$set": {"active_group": None}},
            )
        invalidate_connection_cache(user_id)
        return True
    except Exception as e:
        logger.exception(f"Some error occurred! {e}", exc_info=True)
        return False
