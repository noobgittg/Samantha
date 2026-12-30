import io
import logging
from pyrogram import Client, enums, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from database.gfilters_mdb import add_gfilter, count_gfilters, delete_gfilter, get_gfilters
from info import ADMINS
from utils import get_file_id, gfilterparser, split_quotes

logger = logging.getLogger(__name__)


@Client.on_message(filters.command(["gfilter", "addg"]) & filters.user(ADMINS))
async def add_global_filter(client, message):
    args = (message.text.html if message.text else "").split(None, 1)
    if len(args) < 2:
        return await message.reply_text("❌ ᴜꜱᴀɢᴇ: <code>/gfilter keyword reply</code>", quote=True)

    extracted = split_quotes(args[1])
    text = extracted[0].lower()
    if not message.reply_to_message and len(extracted) < 2:
        return await message.reply_text("❌ ᴀᴅᴅ ᴄᴏɴᴛᴇɴᴛ ᴏʀ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ!", quote=True)

    if len(extracted) >= 2 and not message.reply_to_message:
        reply_text, btn, alert = gfilterparser(extracted[1], text)
        fileid = None
        if not reply_text:
            return await message.reply_text("❌ ʙᴜᴛᴛᴏɴꜱ ᴀʟᴏɴᴇ ᴀʀᴇ ɴᴏᴛ ᴀʟʟᴏᴡᴇᴅ!", quote=True)
    elif message.reply_to_message and message.reply_to_message.reply_markup:
        rm = message.reply_to_message.reply_markup
        btn = rm.inline_keyboard
        msg = get_file_id(message.reply_to_message)
        if msg:
            fileid = msg.file_id
            reply_text = message.reply_to_message.caption.html if message.reply_to_message.caption else ""
        else:
            fileid = None
            reply_text = message.reply_to_message.text.html if message.reply_to_message.text else ""
        alert = None
    elif message.reply_to_message and message.reply_to_message.media:
        msg = get_file_id(message.reply_to_message)
        fileid = msg.file_id if msg else None
        cap = message.reply_to_message.caption.html if message.reply_to_message.caption else ""
        src = extracted[1] if len(extracted) >= 2 else cap
        reply_text, btn, alert = gfilterparser(src or "", text)
    elif message.reply_to_message and message.reply_to_message.text:
        fileid = None
        reply_text, btn, alert = gfilterparser(message.reply_to_message.text.html, text)
    else:
        return

    await add_gfilter("gfilters", text, reply_text, btn, fileid, alert)
    await message.reply_text(f"✅ ɢꜰɪʟᴛᴇʀ <code>{text}</code> ᴀᴅᴅᴇᴅ.", quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command(["viewgfilters", "gfilters"]) & filters.user(ADMINS))
async def list_global_filters(client, message):
    texts = await get_gfilters("gfilters")
    count = await count_gfilters("gfilters")
    if count:
        gfilterlist = f"📦 <b>ᴛᴏᴛᴀʟ ɢꜰɪʟᴛᴇʀꜱ:</b> <code>{count}</code>\n\n" + "\n".join(f"• <code>{t}</code>" for t in texts)
        if len(gfilterlist) > 4096:
            with io.BytesIO(gfilterlist.encode()) as keyword_file:
                keyword_file.name = "gfilters.txt"
                return await message.reply_document(document=keyword_file, quote=True)
    else:
        gfilterlist = "⚠️ ɴᴏ ᴀᴄᴛɪᴠᴇ ɢꜰɪʟᴛᴇʀꜱ ꜰᴏᴜɴᴅ."
    await message.reply_text(text=gfilterlist, quote=True, parse_mode=enums.ParseMode.HTML)


@Client.on_message(filters.command("delg") & filters.user(ADMINS))
async def delete_global_filter(client, message):
    try:
        _, text = message.text.split(" ", 1)
    except ValueError:
        return await message.reply_text("❌ ᴜꜱᴀɢᴇ: <code>/delg keyword</code>", quote=True, parse_mode=enums.ParseMode.HTML)
    await delete_gfilter(message, text.lower().strip(), "gfilters")


@Client.on_message(filters.command("delallg") & filters.user(ADMINS))
async def delete_all_global_filters(client, message):
    await message.reply_text(
        "⚠️ <b>ᴅᴇʟᴇᴛᴇ ᴀʟʟ ɢʟᴏʙᴀʟ ꜰɪʟᴛᴇʀꜱ?</b>",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ ʏᴇꜱ", callback_data="gfiltersdeleteallconfirm")],
            [InlineKeyboardButton("❌ ᴄᴀɴᴄᴇʟ", callback_data="gfiltersdeleteallcancel")],
        ]),
        quote=True,
        parse_mode=enums.ParseMode.HTML,
    )
