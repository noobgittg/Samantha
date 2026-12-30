import base64
import json
import logging
import os
import re
from pyrogram import Client, enums, filters
from database.ia_filterdb import unpack_new_file_id
from info import ADMINS, FILE_STORE_CHANNEL, LOG_CHANNEL, PUBLIC_FILE_STORE
from utils import temp

logger = logging.getLogger(__name__)


async def allowed(_, __, message):
    if PUBLIC_FILE_STORE:
        return True
    if message.from_user and message.from_user.id in ADMINS:
        return True
    return False


@Client.on_message(filters.command(["link", "plink"]) & filters.create(allowed))
async def gen_link_single(bot, message):
    replied = message.reply_to_message
    if not replied:
        return await message.reply("❌ ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴛᴏ ɢᴇɴᴇʀᴀᴛᴇ ᴀ ʟɪɴᴋ.", quote=True)
    file_type = replied.media
    if file_type not in [enums.MessageMediaType.VIDEO, enums.MessageMediaType.AUDIO, enums.MessageMediaType.DOCUMENT]:
        return await message.reply("❌ ʀᴇᴘʟʏ ᴛᴏ ᴀ ꜱᴜᴘᴘᴏʀᴛᴇᴅ ᴍᴇᴅɪᴀ ꜰɪʟᴇ.", quote=True)
    if message.has_protected_content and message.from_user.id not in ADMINS:
        return await message.reply("❌ ᴘʀᴏᴛᴇᴄᴛᴇᴅ ᴄᴏɴᴛᴇɴᴛ ᴄᴀɴɴᴏᴛ ʙᴇ ꜱʜᴀʀᴇᴅ.", quote=True)
    file_id, _ = unpack_new_file_id(getattr(replied, file_type.value).file_id)
    string = "filep_" if message.text.lower().strip().startswith("/plink") else "file_"
    string += file_id
    outstr = base64.urlsafe_b64encode(string.encode("ascii")).decode().strip("=")
    await message.reply(f"🔗 <b>ʜᴇʀᴇ ɪꜱ ʏᴏᴜʀ ʟɪɴᴋ:</b>\n<code>https://t.me/{temp.U_NAME}?start={outstr}</code>", quote=True)


@Client.on_message(filters.command(["batch", "pbatch"]) & filters.create(allowed))
async def gen_link_batch(bot, message):
    if " " not in (message.text or ""):
        return await message.reply(
            "❌ ᴜꜱᴇ ᴄᴏʀʀᴇᴄᴛ ꜰᴏʀᴍᴀᴛ:\n<code>/batch https://t.me/channel/10 https://t.me/channel/20</code>",
            quote=True,
        )
    links = message.text.strip().split(" ")
    if len(links) != 3:
        return await message.reply("❌ ᴜꜱᴀɢᴇ: <code>/batch first_link last_link</code>", quote=True)
    _, first, last = links
    regex = re.compile(r"(https://)?(t\.me/|telegram\.me/|telegram\.dog/)(c/)?(\d+|[a-zA-Z_0-9]+)/(\d+)$")
    f_match = regex.match(first)
    l_match = regex.match(last)
    if not f_match or not l_match:
        return await message.reply("❌ ɪɴᴠᴀʟɪᴅ ᴍᴇꜱꜱᴀɢᴇ ʟɪɴᴋꜱ.", quote=True)

    f_chat_id = f_match.group(4)
    f_msg_id = int(f_match.group(5))
    l_chat_id = l_match.group(4)
    l_msg_id = int(l_match.group(5))
    if f_chat_id.isnumeric():
        f_chat_id = int("-100" + f_chat_id)
    if l_chat_id.isnumeric():
        l_chat_id = int("-100" + l_chat_id)
    if f_chat_id != l_chat_id:
        return await message.reply("❌ ʙᴏᴛʜ ʟɪɴᴋꜱ ᴍᴜꜱᴛ ʙᴇ ꜰʀᴏᴍ ᴛʜᴇ ꜱᴀᴍᴇ ᴄʜᴀᴛ.", quote=True)

    sts = await message.reply("🔄 ɢᴇɴᴇʀᴀᴛɪɴɢ ʙᴀᴛᴄʜ ʟɪɴᴋ...", quote=True)
    if f_chat_id in FILE_STORE_CHANNEL:
        string = f"{f_msg_id}_{l_msg_id}_{f_chat_id}_{message.text.lower().strip()}"
        b_64 = base64.urlsafe_b64encode(string.encode("ascii")).decode().strip("=")
        return await sts.edit(f"🔗 <b>ʙᴀᴛᴄʜ ʟɪɴᴋ:</b>\n<code>https://t.me/{temp.U_NAME}?start=DSTORE-{b_64}</code>")

    outlist = []
    tot = 0
    async for msg in bot.iter_messages(f_chat_id, l_msg_id, f_msg_id):
        if msg.empty or msg.service or not msg.media:
            continue
        try:
            file_type = msg.media
            file = getattr(msg, file_type.value)
            caption = getattr(msg, "caption", "") or ""
            if caption:
                caption = caption.html
            if file:
                outlist.append({
                    "file_id": file.file_id,
                    "caption": caption,
                    "title": getattr(file, "file_name", "") or "File",
                    "size": file.file_size,
                    "protect": message.text.lower().strip().startswith("/pbatch"),
                })
                tot += 1
        except Exception:
            continue

    tmp_file = f"batchmode_{message.from_user.id}.json"
    with open(tmp_file, "w", encoding="utf-8") as out:
        json.dump(outlist, out)
    try:
        target_ch = LOG_CHANNEL or message.chat.id
        post = await bot.send_document(target_ch, tmp_file, file_name="Batch.json", caption="⚠️ ʙᴀᴛᴄʜ ꜰɪʟᴇ ɪɴᴅᴇx")
        file_id, _ = unpack_new_file_id(post.document.file_id)
        await sts.edit(f"🔗 <b>ʙᴀᴛᴄʜ ʟɪɴᴋ ({tot} ꜰɪʟᴇꜱ):</b>\n<code>https://t.me/{temp.U_NAME}?start=BATCH-{file_id}</code>")
    finally:
        if os.path.exists(tmp_file):
            os.remove(tmp_file)
