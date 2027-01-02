import html
import os
from datetime import datetime
from pyrogram import Client, filters, enums
from pyrogram.errors.exceptions.bad_request_400 import UserNotParticipant
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from utils import get_file_id, extract_user


@Client.on_message(filters.command("id"))
async def showid(client, message):
    chat_type = message.chat.type
    if chat_type == enums.ChatType.PRIVATE:
        user_id = message.chat.id
        first = html.escape(message.from_user.first_name or "") if message.from_user else ""
        last = html.escape(message.from_user.last_name or "") if message.from_user else ""
        username = html.escape(message.from_user.username or "") if message.from_user else ""
        dc_id = message.from_user.dc_id if (message.from_user and message.from_user.dc_id) else ""
        await message.reply_text(
            f"<b>➲ First Name:</b> {first}\n<b>➲ Last Name:</b> {last}\n<b>➲ Username:</b> {username}\n<b>➲ Telegram ID:</b> <code>{user_id}</code>\n<b>➲ Data Centre:</b> <code>{dc_id}</code>",
            parse_mode=enums.ParseMode.HTML,
            quote=True,
        )
    elif chat_type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        _id = f"<b>➲ Chat ID</b>: <code>{message.chat.id}</code>\n"
        if message.reply_to_message:
            _id += (
                f"<b>➲ User ID</b>: <code>{message.from_user.id if message.from_user else 'Anonymous'}</code>\n"
                f"<b>➲ Replied User ID</b>: <code>{message.reply_to_message.from_user.id if message.reply_to_message.from_user else 'Anonymous'}</code>\n"
            )
            file_info = get_file_id(message.reply_to_message)
        else:
            _id += f"<b>➲ User ID</b>: <code>{message.from_user.id if message.from_user else 'Anonymous'}</code>\n"
            file_info = get_file_id(message)
        if file_info:
            _id += f"<b>{file_info.message_type}</b>: <code>{file_info.file_id}</code>\n"
        await message.reply_text(_id, parse_mode=enums.ParseMode.HTML, quote=True)


@Client.on_message(filters.command(["info"]))
async def who_is(client, message):
    status_message = await message.reply_text("<code>Fetching user info...</code>", parse_mode=enums.ParseMode.HTML)
    from_user_id, _ = extract_user(message)
    try:
        from_user = await client.get_users(from_user_id)
    except Exception as error:
        await status_message.edit(html.escape(str(error)))
        return
    if from_user is None:
        return await status_message.edit("no valid user_id / message specified")

    first_name = html.escape(from_user.first_name or "")
    last_name = html.escape(from_user.last_name or "") or "<b>None</b>"
    username = f"@{html.escape(from_user.username)}" if from_user.username else "<b>None</b>"
    dc_id = from_user.dc_id or "N/A"
    message_out_str = (
        f"<b>➲First Name:</b> {first_name}\n"
        f"<b>➲Last Name:</b> {last_name}\n"
        f"<b>➲Telegram ID:</b> <code>{from_user.id}</code>\n"
        f"<b>➲Data Centre:</b> <code>{dc_id}</code>\n"
        f"<b>➲User Name:</b> {username}\n"
        f"<b>➲User 𝖫𝗂𝗇𝗄:</b> <a href='tg://user?id={from_user.id}'><b>Click Here</b></a>\n"
    )
    if message.chat.type in (enums.ChatType.SUPERGROUP, enums.ChatType.CHANNEL):
        try:
            chat_member_p = await message.chat.get_member(from_user.id)
            joined_date = (chat_member_p.joined_date or datetime.now()).strftime("%Y.%m.%d %H:%M:%S")
            message_out_str += f"<b>➲Joined this Chat on:</b> <code>{joined_date}</code>\n"
        except UserNotParticipant:
            pass

    buttons = [[InlineKeyboardButton("🔐 Close", callback_data="close_data")]]
    reply_markup = InlineKeyboardMarkup(buttons)
    sent_photo = False
    if from_user.photo:
        local_user_photo = None
        try:
            local_user_photo = await client.download_media(message=from_user.photo.big_file_id)
            if local_user_photo and os.path.exists(local_user_photo):
                await message.reply_photo(
                    photo=local_user_photo,
                    quote=True,
                    reply_markup=reply_markup,
                    caption=message_out_str[:1024],
                    parse_mode=enums.ParseMode.HTML,
                    disable_notification=True,
                )
                sent_photo = True
        except Exception:
            sent_photo = False
        finally:
            if local_user_photo and os.path.exists(local_user_photo):
                try:
                    os.remove(local_user_photo)
                except OSError:
                    pass

    if not sent_photo:
        await message.reply_text(
            text=message_out_str,
            reply_markup=reply_markup,
            quote=True,
            parse_mode=enums.ParseMode.HTML,
            disable_notification=True,
        )
    try:
        await status_message.delete()
    except Exception:
        pass
