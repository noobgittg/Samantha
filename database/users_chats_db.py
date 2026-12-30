"""Async user, chat, verification, and owner admin settings DB layer backed by shared db_pool & core_cache."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Tuple

from database.db_pool import db_pool
from info import (
    AUTO_DELETE,
    AUTO_DELETE_SEC,
    AUTO_FFILTER,
    BASE_URL,
    CACHE_TIME,
    CUSTOM_FILE_CAPTION,
    DATABASE_NAME,
    FLOODWAIT_MAX_SEC,
    IMDB,
    IMDB_TEMPLATE,
    IS_SHORTLINK,
    IS_VERIFY,
    MAX_BTN,
    MAX_B_TN,
    MELCOW_NEW_USERS,
    NO_RESULTS_MSG,
    PROTECT_CONTENT,
    P_TTI_SHOW_OFF,
    SHORTLINK_API,
    SHORTLINK_URL,
    SINGLE_BUTTON,
    SPELL_CHECK_REPLY,
    STREAM_MODE,
    USE_CAPTION_FILTER,
    WATCH_CHUNK_KB,
)
from plugins.core_cache import (
    get_cached_admin_settings,
    get_cached_group_settings,
    get_cached_user_chat,
    invalidate_admin_settings,
    invalidate_chat_cache,
    invalidate_group_settings,
    invalidate_user_cache,
    is_miss,
    set_cached_admin_settings,
    set_cached_group_settings,
    set_cached_user_chat,
)

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, database_name: str = DATABASE_NAME):
        self._db_name = database_name

    @property
    def _client(self):
        return db_pool.get_primary_client()

    @property
    def db(self):
        primary = db_pool.get_primary_db()
        if self._db_name and primary.name != self._db_name:
            return db_pool.get_primary_client()[self._db_name]
        return primary

    @property
    def col(self):
        return self.db.users

    @property
    def grp(self):
        return self.db.groups

    @property
    def verify_col(self):
        return self.db.verify_status

    @property
    def admin_col(self):
        return self.db.admin_settings

    @staticmethod
    def new_user(id: int, name: str) -> Dict[str, Any]:
        return {
            "id": int(id),
            "name": name,
            "ban_status": {"is_banned": False, "ban_reason": ""},
        }

    @staticmethod
    def new_group(id: int, title: str) -> Dict[str, Any]:
        return {
            "id": int(id),
            "title": title,
            "chat_status": {"is_disabled": False, "reason": ""},
        }

    @staticmethod
    def default_group_settings() -> Dict[str, Any]:
        return {
            "button": SINGLE_BUTTON,
            "botpm": P_TTI_SHOW_OFF,
            "file_secure": PROTECT_CONTENT,
            "imdb": IMDB,
            "spell_check": SPELL_CHECK_REPLY,
            "welcome": MELCOW_NEW_USERS,
            "auto_delete": AUTO_DELETE,
            "auto_ffilter": AUTO_FFILTER,
            "max_btn": MAX_BTN,
            "template": IMDB_TEMPLATE,
            "shortlink": SHORTLINK_URL,
            "shortlink_api": SHORTLINK_API,
            "is_shortlink": IS_SHORTLINK,
        }

    @staticmethod
    def default_admin_settings() -> Dict[str, Any]:
        try:
            default_max_btn = int(MAX_B_TN)
        except (TypeError, ValueError):
            default_max_btn = 10
        return {
            "auto_ffilter": bool(AUTO_FFILTER),
            "imdb": bool(IMDB),
            "spell_check": bool(SPELL_CHECK_REPLY),
            "auto_delete": bool(AUTO_DELETE),
            "file_secure": bool(PROTECT_CONTENT),
            "single_button": bool(SINGLE_BUTTON),
            "botpm_mode": bool(P_TTI_SHOW_OFF),
            "is_shortlink": bool(IS_SHORTLINK),
            "is_verify": bool(IS_VERIFY),
            "stream_watch": bool(STREAM_MODE),
            "welcome_msg": bool(MELCOW_NEW_USERS),
            "no_results_msg": bool(NO_RESULTS_MSG),
            "maintenance_mode": False,
            "use_caption_filter": bool(USE_CAPTION_FILTER),
            "log_channel_alerts": True,
            "max_btn": default_max_btn,
            "cache_ttl": int(CACHE_TIME),
            "auto_delete_sec": int(AUTO_DELETE_SEC),
            "floodwait_max_sec": int(FLOODWAIT_MAX_SEC),
            "watch_chunk_kb": int(WATCH_CHUNK_KB),
            "base_url": (BASE_URL or "").rstrip("/"),
            "custom_caption": CUSTOM_FILE_CAPTION or "",
            "shortlink_url": SHORTLINK_URL or "",
        }

    async def ping(self) -> bool:
        return await db_pool.ping("primary")

    async def ensure_indexes(self) -> None:
        await db_pool.ensure_indexes()

    async def add_user(self, id: int, name: str) -> None:
        uid = int(id)
        doc = self.new_user(uid, name)
        await self.col.update_one({"id": uid}, {"$setOnInsert": doc}, upsert=True)
        invalidate_user_cache(uid)
        set_cached_user_chat(f"exists:{uid}", True)

    async def is_user_exist(self, id: int) -> bool:
        uid = int(id)
        cache_key = f"exists:{uid}"
        cached = get_cached_user_chat(cache_key)
        if not is_miss(cached):
            return bool(cached)
        user = await self.col.find_one({"id": uid}, {"_id": 1})
        exists = bool(user)
        set_cached_user_chat(cache_key, exists)
        return exists

    async def total_users_count(self) -> int:
        return await self.col.count_documents({})

    async def remove_ban(self, id: int) -> None:
        uid = int(id)
        ban_status = {"is_banned": False, "ban_reason": ""}
        await self.col.update_one({"id": uid}, {"$set": {"ban_status": ban_status}})
        invalidate_user_cache(uid)

    async def ban_user(self, user_id: int, ban_reason: str = "No Reason") -> None:
        uid = int(user_id)
        ban_status = {"is_banned": True, "ban_reason": ban_reason}
        await self.col.update_one({"id": uid}, {"$set": {"ban_status": ban_status}})
        invalidate_user_cache(uid)

    async def get_ban_status(self, id: int) -> Dict[str, Any]:
        uid = int(id)
        cache_key = f"ban:{uid}"
        cached = get_cached_user_chat(cache_key)
        if not is_miss(cached):
            return dict(cached)
        default = {"is_banned": False, "ban_reason": ""}
        user = await self.col.find_one({"id": uid}, {"ban_status": 1, "_id": 0})
        res = dict(user.get("ban_status", default)) if user else default
        set_cached_user_chat(cache_key, res)
        return dict(res)

    async def get_all_users(self) -> List[Dict[str, Any]]:
        return await self.col.find({}).to_list(length=None)

    async def delete_user(self, user_id: int) -> None:
        uid = int(user_id)
        await self.col.delete_many({"id": uid})
        invalidate_user_cache(uid)

    async def get_banned(self) -> Tuple[List[int], List[int]]:
        cached = get_cached_user_chat("banned_all")
        if not is_miss(cached):
            return list(cached[0]), list(cached[1])
        users_cursor = self.col.find({"ban_status.is_banned": True}, {"id": 1, "_id": 0})
        chats_cursor = self.grp.find({"chat_status.is_disabled": True}, {"id": 1, "_id": 0})
        users_docs, chats_docs = await asyncio.gather(
            users_cursor.to_list(length=None),
            chats_cursor.to_list(length=None),
        )
        b_users = [doc["id"] for doc in users_docs if "id" in doc]
        b_chats = [doc["id"] for doc in chats_docs if "id" in doc]
        set_cached_user_chat("banned_all", (b_users, b_chats))
        return list(b_users), list(b_chats)

    async def add_chat(self, chat: int, title: str) -> None:
        cid = int(chat)
        doc = self.new_group(cid, title)
        await self.grp.update_one({"id": cid}, {"$setOnInsert": doc}, upsert=True)
        invalidate_chat_cache(cid)

    async def get_chat(self, chat: int) -> Any:
        cid = int(chat)
        cache_key = f"chat:{cid}"
        cached = get_cached_user_chat(cache_key)
        if not is_miss(cached):
            return cached
        doc = await self.grp.find_one({"id": cid}, {"chat_status": 1, "_id": 0})
        res = False if not doc else doc.get("chat_status", False)
        set_cached_user_chat(cache_key, res)
        return res

    async def re_enable_chat(self, id: int) -> None:
        cid = int(id)
        chat_status = {"is_disabled": False, "reason": ""}
        await self.grp.update_one({"id": cid}, {"$set": {"chat_status": chat_status}})
        invalidate_chat_cache(cid)

    async def update_settings(self, id: int, settings: Dict[str, Any]) -> None:
        cid = int(id)
        await self.grp.update_one(
            {"id": cid},
            {
                "$set": {"settings": settings},
                "$setOnInsert": {
                    "id": cid,
                    "title": str(cid),
                    "chat_status": {"is_disabled": False, "reason": ""},
                },
            },
            upsert=True,
        )
        invalidate_group_settings(cid)
        set_cached_group_settings(cid, dict(settings))

    async def get_settings(self, id: int) -> Dict[str, Any]:
        cid = int(id)
        cached = get_cached_group_settings(cid)
        if not is_miss(cached):
            return dict(cached)
        default = self.default_group_settings()
        chat = await self.grp.find_one({"id": cid}, {"settings": 1, "_id": 0})
        if chat and isinstance(chat.get("settings"), dict):
            merged = dict(default)
            merged.update(chat["settings"])
        else:
            merged = default
        set_cached_group_settings(cid, merged)
        return dict(merged)

    async def disable_chat(self, chat: int, reason: str = "No Reason") -> None:
        cid = int(chat)
        chat_status = {"is_disabled": True, "reason": reason}
        await self.grp.update_one({"id": cid}, {"$set": {"chat_status": chat_status}})
        invalidate_chat_cache(cid)

    async def total_chat_count(self) -> int:
        return await self.grp.count_documents({})

    async def get_all_chats(self) -> List[Dict[str, Any]]:
        return await self.grp.find({}).to_list(length=None)

    async def get_verified(self, userid: int) -> Dict[str, str]:
        uid = int(userid)
        cache_key = f"verify:{uid}"
        cached = get_cached_user_chat(cache_key)
        if not is_miss(cached):
            return dict(cached)
        default = {"date": "1999-12-31", "time": "23:59:59"}
        doc = await self.verify_col.find_one({"id": uid}, {"date": 1, "time": 1, "_id": 0})
        res = {"date": doc.get("date", "1999-12-31"), "time": doc.get("time", "23:59:59")} if doc else default
        set_cached_user_chat(cache_key, res)
        return dict(res)

    async def update_verification(self, userid: int, date_temp: str, time_temp: str) -> None:
        uid = int(userid)
        payload = {"date": str(date_temp), "time": str(time_temp)}
        await self.verify_col.update_one(
            {"id": uid},
            {"$set": payload, "$setOnInsert": {"id": uid}},
            upsert=True,
        )
        invalidate_user_cache(uid)
        set_cached_user_chat(f"verify:{uid}", payload)

    async def get_admin_settings(self, force_refresh: bool = False) -> Dict[str, Any]:
        defaults = self.default_admin_settings()
        if not force_refresh:
            cached = get_cached_admin_settings("global")
            if not is_miss(cached):
                return dict(cached)
        try:
            doc = await self.admin_col.find_one({"_id": "global"})
            if doc:
                merged = dict(defaults)
                for k, v in doc.items():
                    if k != "_id":
                        merged[k] = v
                set_cached_admin_settings(merged, "global")
                return dict(merged)
            await self.admin_col.update_one(
                {"_id": "global"},
                {"$setOnInsert": defaults},
                upsert=True,
            )
        except Exception as e:
            logger.warning(f"⚠️ ᴀᴅᴍɪɴ ꜱᴇᴛᴛɪɴɢꜱ ꜰᴀʟʟʙᴀᴄᴋ | err={type(e).__name__}")
        set_cached_admin_settings(defaults, "global")
        return dict(defaults)

    async def update_admin_setting(self, key: str, value: Any) -> Dict[str, Any]:
        return await self.update_admin_settings({key: value})

    async def update_admin_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        clean_updates = {k: v for k, v in updates.items() if k != "_id"}
        current = await self.get_admin_settings()
        current.update(clean_updates)
        try:
            await self.admin_col.update_one(
                {"_id": "global"},
                {"$set": clean_updates},
                upsert=True,
            )
        except Exception as e:
            logger.error(f"❌ ᴀᴅᴍɪɴ ꜱᴇᴛᴛɪɴɢꜱ ᴡʀɪᴛᴇ ꜰᴀɪʟᴇᴅ | err={type(e).__name__}")
        invalidate_admin_settings()
        set_cached_admin_settings(current, "global")
        return dict(current)

    async def reset_admin_settings(self) -> Dict[str, Any]:
        defaults = self.default_admin_settings()
        try:
            await self.admin_col.replace_one(
                {"_id": "global"},
                {"_id": "global", **defaults},
                upsert=True,
            )
        except Exception as e:
            logger.error(f"❌ ᴀᴅᴍɪɴ ꜱᴇᴛᴛɪɴɢꜱ ʀᴇꜱᴇᴛ ꜰᴀɪʟᴇᴅ | err={type(e).__name__}")
        invalidate_admin_settings()
        set_cached_admin_settings(defaults, "global")
        return dict(defaults)


db = Database(DATABASE_NAME)
