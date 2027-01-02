"""Unified production entrypoint for Samantha on Koyeb Free Tier (512MB RAM)."""

import asyncio
import logging
import logging.config
from datetime import date, datetime
from typing import AsyncGenerator, Optional, Union

try:
    asyncio.get_running_loop()
except RuntimeError:
    asyncio.set_event_loop(asyncio.new_event_loop())

import os
import sys
import pytz
from aiohttp import ClientSession, ClientTimeout, web as webserver

from plugins.core_style import setup_logging

try:
    logging.config.fileConfig("logging.conf", disable_existing_loggers=False)
except Exception:
    pass
setup_logging()

from pyrogram import Client, __version__, types
from pyrogram.raw.all import layer

from Script import script
from database.db_pool import close_db_pool, startup_init
from database.ia_filterdb import auto_switch_db, choose_mediaDB
from database.users_chats_db import db
from info import (
    API_HASH,
    API_ID,
    BASE_URL,
    BOT_TOKEN,
    DATABASE_URI,
    LOG_CHANNEL,
    LOG_STR,
    OWNER_ID,
    PORT,
    SESSION,
)
from plugins.core_cache import close_http_session
from plugins.flood_shield import close_http_sessions, register_bot_client, safe_send_message
from plugins.streamer import set_bot_client
from plugins.webcode import bot_run
from sample_info import tempDict
from utils import cancel_pending_deletes, get_admin_settings, temp

logger = logging.getLogger(__name__)
KEEP_ALIVE_URL = (os.environ.get("KEEP_ALIVE_URL") or BASE_URL or "https://handicapped-audra-filterbotkn-27aa5fb6.koyeb.app/").strip()
RESTART_INTERVAL_SEC = 4 * 24 * 3600


async def keep_alive_loop() -> None:
    port = int(PORT or 8080)
    urls = list(dict.fromkeys([u for u in (KEEP_ALIVE_URL, f"http://127.0.0.1:{port}/health") if u]))
    timeout = ClientTimeout(total=3.5)
    inflight: dict[str, asyncio.Task] = {}

    async def _ping(session: ClientSession, url: str) -> None:
        try:
            async with session.get(url) as resp:
                await resp.read()
        except Exception:
            pass

    async with ClientSession(timeout=timeout) as session:
        while True:
            try:
                for url in urls:
                    t = inflight.get(url)
                    if t and not t.done():
                        continue
                    inflight[url] = asyncio.create_task(_ping(session, url))
                await asyncio.sleep(4)
                inflight = {k: v for k, v in inflight.items() if not v.done()}
            except asyncio.CancelledError:
                break


async def auto_restart_loop(bot: "Bot") -> None:
    try:
        await asyncio.sleep(RESTART_INTERVAL_SEC)
        await bot.stop()
        os.execv(sys.executable, [sys.executable, *sys.argv])
    except asyncio.CancelledError:
        pass


async def db_monitor() -> None:
    while True:
        try:
            await auto_switch_db()
        except asyncio.CancelledError:
            break
        except Exception:
            pass
        await asyncio.sleep(300)


class Bot(Client):
    def __init__(self):
        super().__init__(
            name=SESSION,
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=BOT_TOKEN,
            workers=32,
            plugins={"root": "plugins"},
            sleep_threshold=20,
        )
        self._web_runner: Optional[webserver.AppRunner] = None
        self._bg_tasks: list[asyncio.Task] = []

    async def start(self):
        await startup_init()
        await choose_mediaDB()
        await auto_switch_db()
        await get_admin_settings(force_refresh=True)
        try:
            b_users, b_chats = await db.get_banned()
            temp.BANNED_USERS = b_users
            temp.BANNED_CHATS = b_chats
        except Exception:
            temp.BANNED_USERS = []
            temp.BANNED_CHATS = []

        await super().start()
        me = await self.get_me()
        temp.ME = me.id
        temp.BOT = self
        temp.U_NAME = me.username
        temp.B_NAME = me.first_name
        self.username = f"@{me.username}" if me.username else str(me.id)

        register_bot_client(self, LOG_CHANNEL)
        set_bot_client(self)

        tz = pytz.timezone("Asia/Kolkata")
        now = datetime.now(tz)
        if LOG_CHANNEL:
            await safe_send_message(
                self,
                LOG_CHANNEL,
                script.RESTART_TXT.format(date.today(), now.strftime("%H:%M:%S %p")),
            )

        for owner_uid in OWNER_ID:
            await safe_send_message(self, owner_uid, "✅ ʙᴏᴛ ʀᴇꜱᴛᴀʀᴛᴇᴅ & ʀᴇᴀᴅʏ.")

        self._bg_tasks.append(asyncio.create_task(db_monitor()))
        self._bg_tasks.append(asyncio.create_task(keep_alive_loop()))
        self._bg_tasks.append(asyncio.create_task(auto_restart_loop(self)))
        logger.info("🚀 ʙᴏᴛ ꜱᴛᴀʀᴛᴇᴅ | ꜱᴇʀᴠɪᴄᴇ ᴀᴄᴛɪᴠᴇ")
        logger.info("💓 ᴋᴇᴇᴘ-ᴀʟɪᴠᴇ ꜱᴄʜᴇᴅᴜʟᴇᴅ | 4ꜱ ɪɴᴛᴇʀᴠᴀʟ")
        logger.info("♻️ ᴀᴜᴛᴏ-ʀᴇꜱᴛᴀʀᴛ ꜱᴄʜᴇᴅᴜʟᴇᴅ | 4ᴅ")
        self._web_runner = webserver.AppRunner(await bot_run(self), access_log=None)
        await self._web_runner.setup()
        web_port = int(PORT or 8080)
        await webserver.TCPSite(self._web_runner, "0.0.0.0", web_port).start()

    async def stop(self, *args):
        cancel_pending_deletes()
        for task in self._bg_tasks:
            if not task.done():
                task.cancel()
        if self._bg_tasks:
            await asyncio.gather(*self._bg_tasks, return_exceptions=True)
        self._bg_tasks.clear()
        if self._web_runner is not None:
            try:
                await self._web_runner.cleanup()
            except Exception:
                pass
        await close_http_session()
        await close_http_sessions()
        await close_db_pool()
        await super().stop()

    async def iter_messages(
        self,
        chat_id: Union[int, str],
        limit: int,
        offset: int = 0,
    ) -> Optional[AsyncGenerator["types.Message", None]]:
        current = max(1, int(offset))
        target = int(limit)
        while current <= target:
            end = min(target, current + 199)
            messages = await self.get_messages(chat_id, list(range(current, end + 1)))
            if not messages:
                break
            if not isinstance(messages, list):
                messages = [messages]
            for msg in messages:
                yield msg
            current = end + 1


if __name__ == "__main__":
    Bot().run()
