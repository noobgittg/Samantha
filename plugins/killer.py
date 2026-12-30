import asyncio
import re
from pyrogram import Client, filters, enums
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from pyrogram.errors import FloodWait, RPCError
from database.ia_filterdb import Media, Media2
from info import ADMINS

DATABASES = (Media, Media2)

DELETE_BATCH_SIZE = 80
EDIT_UPDATE_INTERVAL = 2.5  # seconds

ADMIN_LOG = ADMINS[0] if ADMINS else None  # ensure defined


async def safe_edit_message(msg: Message, text: str):
    try:
        await msg.edit_text(text)
    except FloodWait as e:
        await asyncio.sleep(e.value + 1.5)
        try:
            await msg.edit_text(text)
        except:
            pass
    except Exception:
        pass


async def count_matching_files(db, regex_query):
    try:
        return await db.collection.count_documents({"file_name": regex_query})
    except Exception:
        return 0


async def batch_hard_delete(client, db, regex_query, progress_msg: Message, keyword: str):
    deleted_count = 0
    last_edit_time = asyncio.get_event_loop().time()

    while True:
        try:
            cursor = db.collection.find(
                {"file_name": regex_query},
                projection={"_id": 1}
            ).limit(DELETE_BATCH_SIZE)

            docs = await cursor.to_list(length=DELETE_BATCH_SIZE)

            if not docs:
                break

            ids_to_delete = [doc["_id"] for doc in docs]

            result = await db.collection.delete_many({"_id": {"$in": ids_to_delete}})
            deleted_count += result.deleted_count

            current_time = asyncio.get_event_loop().time()
            if current_time - last_edit_time >= EDIT_UPDATE_INTERVAL:
                await safe_edit_message(
                    progress_msg,
                    f"⚡ ᴋɪʟʟɪɴɢ ꜰɪʟᴇs ᴄᴏɴᴛᴀɪɴɪɴɢ: `{keyword}`\n\n"
                    f"🗑 ᴅᴇʟᴇᴛᴇᴅ sᴏ ꜰᴀʀ: <b>{deleted_count:,}</b>"
                )
                last_edit_time = current_time

            await asyncio.sleep(0.6)  # gentle rate limit

        except FloodWait as fw:
            await asyncio.sleep(fw.value + 2)
        except RPCError as e:
            try:
                if ADMIN_LOG:
                    await client.send_message(ADMIN_LOG, f"ᴋɪʟʟ ᴇʀʀᴏʀ ɪɴ ᴅʙ:\n{str(e)}")
            except:
                pass
            await asyncio.sleep(3)
        except Exception as e:
            try:
                if ADMIN_LOG:
                    await client.send_message(ADMIN_LOG, f"ᴜɴᴇxᴘᴇᴄᴛᴇᴅ ᴋɪʟʟ ᴇʀʀᴏʀ:\n{str(e)}")
            except:
                pass
            break

    return deleted_count


@Client.on_message(filters.command("kill") & filters.user(ADMINS) & filters.private)
async def start_kill_command(client: Client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text(
            "❗ ᴜsᴀɢᴇ:\n<code>/kill keyword or phrase</code>\n\n"
            "ᴅᴇʟᴇᴛᴇs ᴀʟʟ ꜰɪʟᴇs ᴄᴏɴᴛᴀɪɴɪɴɢ ᴛʜᴇ ᴋᴇʏᴡᴏʀᴅ (ᴄᴀsᴇ-ɪɴsᴇɴsɪᴛɪᴠᴇ)"
        )

    keyword = message.text.split(maxsplit=1)[1].strip()
    if not keyword:
        return await message.reply_text("ᴋᴇʏᴡᴏʀᴅ ᴄᴀɴɴᴏᴛ ʙᴇ ᴇᴍᴘᴛʏ.")

    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔥 ᴋɪʟʟ ɴᴏᴡ", callback_data=f"kill_confirm#{keyword}"),
            InlineKeyboardButton("ᴄᴀɴᴄᴇʟ", callback_data="close_data")
        ]
    ])

    await message.reply_text(
        f"<b>⚠️ ʜᴀʀᴅ ᴅᴇʟᴇᴛᴇ ᴡᴀʀɴɪɴɢ</b>\n\n"
        f"ꜰɪʟᴇs ᴄᴏɴᴛᴀɪɴɪɴɢ:\n<code>{keyword}</code>\n\n"
        f"ᴛʜɪs ᴀᴄᴛɪᴏɴ ɪs <b>ᴘᴇʀᴍᴀɴᴇɴᴛ</b> ᴀɴᴅ ᴄᴀɴɴᴏᴛ ʙᴇ ᴜɴᴅᴏɴᴇ.\n"
        f"ᴄᴏɴᴛɪɴᴜᴇ?",
        reply_markup=markup
    )


@Client.on_callback_query(filters.regex(r"^kill_confirm#"))
async def execute_kill_files(client: Client, query: CallbackQuery):
    await query.answer("sᴛᴀʀᴛɪɴɢ ᴅᴇʟᴇᴛɪᴏɴ...", show_alert=False)

    keyword = query.data.split("#", 1)[1].strip()
    regex_pattern = re.compile(re.escape(keyword), re.IGNORECASE)

    status_msg = await query.message.edit_text(
        f"🔍 sᴄᴀɴɴɪɴɢ ᴅᴀᴛᴀʙᴀsᴇs ꜰᴏʀ: <code>{keyword}</code> ..."
    )

    total_files = 0
    for db in DATABASES:
        total_files += await count_matching_files(db, regex_pattern)

    if total_files == 0:
        await safe_edit_message(
            status_msg,
            f"✓ ɴᴏ ꜰɪʟᴇs ꜰᴏᴜɴᴅ ᴄᴏɴᴛᴀɪɴɪɴɢ: <code>{keyword}</code>"
        )
        return

    await safe_edit_message(
        status_msg,
        f"🗂 ꜰᴏᴜɴᴅ <b>{total_files:,}</b> ꜰɪʟᴇs\n\n"
        f"sᴛᴀʀᴛɪɴɢ ᴘᴇʀᴍᴀɴᴇɴᴛ ᴅᴇʟᴇᴛɪᴏɴ...\n"
        f"ᴋᴇʏᴡᴏʀᴅ: <code>{keyword}</code>"
    )

    deleted_total = 0

    for db in DATABASES:
        try:
            deleted = await batch_hard_delete(client, db, regex_pattern, status_msg, keyword)
            deleted_total += deleted
        except Exception as e:
            try:
                if ADMIN_LOG:
                    await client.send_message(ADMIN_LOG, f"ᴋɪʟʟ ꜰᴀɪʟᴇᴅ ɪɴ ᴏɴᴇ ᴅʙ:\n{str(e)}")
            except:
                pass

    await safe_edit_message(
        status_msg,
        f"🛑 <b>ᴋɪʟʟ ᴏᴘᴇʀᴀᴛɪᴏɴ ᴄᴏᴍᴘʟᴇᴛᴇᴅ</b>\n\n"
        f"ᴋᴇʏᴡᴏʀᴅ: <code>{keyword}</code>\n"
        f"ᴛᴏᴛᴀʟ ᴅᴇʟᴇᴛᴇᴅ: <b>{deleted_total:,}</b> ꜰɪʟᴇs ✓"
    )


@Client.on_callback_query(filters.regex("^close_data$"))
async def close_kill_panel(client: Client, query: CallbackQuery):
    await query.answer()
    try:
        await query.message.delete()
    except:
        pass
