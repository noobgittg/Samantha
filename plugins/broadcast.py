import asyncio
import datetime
import time
from typing import Tuple

from pyrogram import Client, filters
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from database.users_chats_db import db
from info import ADMINS
from plugins.core_cache import broadcast_cache
from plugins.flood_shield import open_breaker, safe_edit_text
from utils import broadcast_messages


class AsyncRateLimiter:
    def __init__(self, max_calls: int = 20, period: float = 1.0):
        self.max_calls = max_calls
        self.period = period
        self.calls: list[float] = []
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            self.calls = [t for t in self.calls if now - t < self.period]
            if len(self.calls) >= self.max_calls:
                wait_time = self.period - (now - self.calls[0])
                if wait_time > 0:
                    await asyncio.sleep(wait_time)
            self.calls.append(time.monotonic())


rate_limiter = AsyncRateLimiter(max_calls=20, period=1.0)


class BroadcastProgress:
    def __init__(self, total: int, is_chat: bool = False):
        self.total = total
        self.completed = 0
        self.success = 0
        self.blocked = 0
        self.deleted = 0
        self.failed = 0
        self.is_chat = is_chat
        self.start_time = time.time()

    @property
    def elapsed(self) -> str:
        return str(datetime.timedelta(seconds=int(time.time() - self.start_time)))

    @property
    def progress_percent(self) -> float:
        return (self.completed / self.total * 100) if self.total > 0 else 0.0

    async def format_message(self) -> str:
        bar_length = 20
        filled = int(bar_length * self.completed // self.total) if self.total > 0 else 0
        bar = "▓" * filled + "░" * (bar_length - filled)
        if self.is_chat:
            return (
                f"**⚡ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴘʀᴏɢʀᴇꜱꜱ**\n\n"
                f"┌───「 **ᴘʀᴏɢʀᴇꜱꜱ** 」\n"
                f"│  {bar} `{self.progress_percent:.1f}%`\n│\n"
                f"├──「 **ꜱᴛᴀᴛɪꜱᴛɪᴄꜱ** 」\n"
                f"│  📊 ᴛᴏᴛᴀʟ: `{self.total:,}`\n"
                f"│  ✅ ᴄᴏᴍᴘʟᴇᴛᴇᴅ: `{self.completed:,}`\n"
                f"│  ✓ ꜱᴜᴄᴄᴇꜱꜱ: `{self.success:,}`\n"
                f"│  ❌ ꜰᴀɪʟᴇᴅ: `{self.failed:,}`\n│\n"
                f"├──「 **ᴛɪᴍᴇ** 」\n"
                f"│  ⏱️ ᴇʟᴀᴘꜱᴇᴅ: `{self.elapsed}`\n"
                f"└──「 **ʟɪᴠᴇ ᴘʀᴏɢʀᴇꜱꜱ** 」──"
            )
        return (
            f"**⚡ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴘʀᴏɢʀᴇꜱꜱ**\n\n"
            f"┌───「 **ᴘʀᴏɢʀᴇꜱꜱ** 」\n"
            f"│  {bar} `{self.progress_percent:.1f}%`\n│\n"
            f"├──「 **ᴜꜱᴇʀ ꜱᴛᴀᴛɪꜱᴛɪᴄꜱ** 」\n"
            f"│  👥 ᴛᴏᴛᴀʟ: `{self.total:,}`\n"
            f"│  ✅ ᴄᴏᴍᴘʟᴇᴛᴇᴅ: `{self.completed:,}`\n"
            f"│  ✓ ꜱᴜᴄᴄᴇꜱꜱ: `{self.success:,}`\n"
            f"│  🚫 ʙʟᴏᴄᴋᴇᴅ: `{self.blocked:,}`\n"
            f"│  🗑️ ᴅᴇʟᴇᴛᴇᴅ: `{self.deleted:,}`\n"
            f"│  ⚠️ ꜰᴀɪʟᴇᴅ: `{self.failed:,}`\n│\n"
            f"├──「 **ᴛɪᴍᴇ** 」\n"
            f"│  ⏱️ ᴇʟᴀᴘꜱᴇᴅ: `{self.elapsed}`\n"
            f"└──「 **ʟɪᴠᴇ ᴘʀᴏɢʀᴇꜱꜱ** 」──"
        )


async def process_broadcast_batch(
    items: list,
    message_obj: Message,
    is_chat: bool = False,
) -> Tuple[int, int, int, int]:
    sem = asyncio.Semaphore(10)

    async def _send_one(item_id: int) -> str:
        async with sem:
            await rate_limiter.acquire()
            try:
                ok, status = await broadcast_messages(int(item_id), message_obj, is_chat=is_chat)
                if ok:
                    return "Success"
                return status
            except FloodWait as e:
                wait_s = int(getattr(e, "value", 0) or 0)
                if wait_s > 20:
                    open_breaker(item_id, wait_s, "broadcast")
                    return "FloodWait"
                await asyncio.sleep(wait_s + 0.5)
                try:
                    ok, status = await broadcast_messages(int(item_id), message_obj, is_chat=is_chat)
                    return "Success" if ok else status
                except Exception:
                    return "Error"
            except Exception:
                return "Error"

    results = await asyncio.gather(*(_send_one(int(x)) for x in items), return_exceptions=True)
    success = blocked = deleted = failed = 0
    for r in results:
        if r == "Success":
            success += 1
        elif r == "Blocked":
            blocked += 1
        elif r == "Deleted":
            deleted += 1
        else:
            failed += 1
    return success, blocked, deleted, failed


@Client.on_message(filters.command("broadcast") & filters.user(ADMINS))
async def user_broadcast(bot: Client, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("❌ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴡɪᴛʜ /broadcast", quote=True)
    users = await db.get_all_users()
    b_msg = message.reply_to_message
    user_list = [int(u["id"]) for u in users if u.get("id") is not None]
    if not user_list:
        return await message.reply_text("⚠️ ɴᴏ ᴜꜱᴇʀꜱ ꜰᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀꜱᴇ.", quote=True)

    sts = await message.reply_text("**⚡ ɪɴɪᴛɪᴀʟɪᴢɪɴɢ ʙʀᴏᴀᴅᴄᴀꜱᴛ...**")
    total_users = len(user_list)
    progress = BroadcastProgress(total_users, is_chat=False)
    broadcast_cache["last_user_broadcast"] = {"total": total_users, "started": time.time()}

    batch_size = 50
    for i in range(0, total_users, batch_size):
        batch = user_list[i : i + batch_size]
        success, blocked, deleted, failed = await process_broadcast_batch(batch, b_msg, is_chat=False)
        progress.completed += len(batch)
        progress.success += success
        progress.blocked += blocked
        progress.deleted += deleted
        progress.failed += failed
        if (i // batch_size) % 2 == 0 or progress.completed >= total_users:
            await safe_edit_text(sts, await progress.format_message())

    final_message = (
        f"**✅ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇᴅ**\n\n"
        f"┌──「 **ꜱᴜᴍᴍᴀʀʏ** 」\n"
        f"│  ⏱️ ᴛɪᴍᴇ: `{progress.elapsed}`\n"
        f"│  👥 ᴛᴏᴛᴀʟ: `{total_users:,}`\n"
        f"│  ✓ ꜱᴜᴄᴄᴇꜱꜱ: `{progress.success:,}`\n"
        f"│  🚫 ʙʟᴏᴄᴋᴇᴅ: `{progress.blocked:,}`\n"
        f"│  🗑️ ᴅᴇʟᴇᴛᴇᴅ: `{progress.deleted:,}`\n"
        f"│  ⚠️ ꜰᴀɪʟᴇᴅ: `{progress.failed:,}`\n"
        f"└──「 **ᴘᴏᴡᴇʀᴇᴅ ʙʏ ᴀꜱʏɴᴄ ᴇɴɢɪɴᴇ** 」"
    )
    await safe_edit_text(sts, final_message)


@Client.on_message(filters.command("grp_broadcast") & filters.user(ADMINS))
async def group_broadcast(bot: Client, message: Message):
    if not message.reply_to_message:
        return await message.reply_text("❌ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴡɪᴛʜ /grp_broadcast", quote=True)
    chats = await db.get_all_chats()
    b_msg = message.reply_to_message
    chat_list = [int(c["id"]) for c in chats if c.get("id") is not None]
    if not chat_list:
        return await message.reply_text("⚠️ ɴᴏ ɢʀᴏᴜᴘꜱ ꜰᴏᴜɴᴅ ɪɴ ᴅᴀᴛᴀʙᴀꜱᴇ.", quote=True)

    sts = await message.reply_text("**⚡ ɪɴɪᴛɪᴀʟɪᴢɪɴɢ ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀꜱᴛ...**")
    total_chats = len(chat_list)
    progress = BroadcastProgress(total_chats, is_chat=True)
    broadcast_cache["last_group_broadcast"] = {"total": total_chats, "started": time.time()}

    batch_size = 30
    for i in range(0, total_chats, batch_size):
        batch = chat_list[i : i + batch_size]
        success, _, _, failed = await process_broadcast_batch(batch, b_msg, is_chat=True)
        progress.completed += len(batch)
        progress.success += success
        progress.failed += failed
        if (i // batch_size) % 2 == 0 or progress.completed >= total_chats:
            await safe_edit_text(sts, await progress.format_message())

    final_message = (
        f"**✅ ɢʀᴏᴜᴘ ʙʀᴏᴀᴅᴄᴀꜱᴛ ᴄᴏᴍᴘʟᴇᴛᴇᴅ**\n\n"
        f"┌──「 **ꜱᴜᴍᴍᴀʀʏ** 」\n"
        f"│  ⏱️ ᴛɪᴍᴇ: `{progress.elapsed}`\n"
        f"│  💬 ᴛᴏᴛᴀʟ: `{total_chats:,}`\n"
        f"│  ✓ ꜱᴜᴄᴄᴇꜱꜱ: `{progress.success:,}`\n"
        f"│  ❌ ꜰᴀɪʟᴇᴅ: `{progress.failed:,}`\n"
        f"└──「 **ᴘᴏᴡᴇʀᴇᴅ ʙʏ ᴀꜱʏɴᴄ ᴇɴɢɪɴᴇ** 」"
    )
    await safe_edit_text(sts, final_message)
