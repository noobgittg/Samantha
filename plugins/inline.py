import logging
from pyrogram import Client, emoji, filters
from pyrogram.errors.exceptions.bad_request_400 import QueryIdInvalid
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultCachedDocument, InlineQuery
from database.ia_filterdb import get_search_results
from utils import is_subscribed, get_size, temp
from info import *

logger = logging.getLogger(__name__)
cache_time = 0 if AUTH_USERS or AUTH_CHANNEL else CACHE_TIME

async def inline_users(query: InlineQuery):
    """✅ ᴜꜱᴇʀ ᴀᴜᴛʜᴇɴᴛɪᴄᴀᴛɪᴏɴ ᴄʜᴇᴄᴋ"""
    
    if AUTH_USERS:
        if query.from_user and query.from_user.id in AUTH_USERS:
            return True
        else:
            return False
            
    if query.from_user and query.from_user.id not in temp.BANNED_USERS:
        return True
        
    return False

@Client.on_inline_query()
async def answer(bot, query):
    """🎯 ᴍᴀɪɴ ɪɴʟɪɴᴇ Qᴜᴇʀʏ ʜᴀɴᴅʟᴇʀ"""
    
    if not await inline_users(query):
        await query.answer(
            results=[],
            cache_time=0,
            switch_pm_text='⚡ ᴜɴᴀᴜᴛʜᴏʀɪᴢᴇᴅ',
            switch_pm_parameter="hehe"
        )
        return

    invite_links = await is_subscribed(bot, query=query)
    
    if AUTH_CHANNEL and len(invite_links) >= 1:
        await query.answer(
            results=[],
            cache_time=0,
            switch_pm_text='📢 ᴘʟᴇᴀꜱᴇ ꜱᴜʙꜱᴄʀɪʙᴇ ᴛᴏ ᴜꜱᴇ ᴛʜɪꜱ ʙᴏᴛ',
            switch_pm_parameter="subscribe"
        )
        return

    results = []
    
    if '|' in query.query:
        string, file_type = query.query.split('|', maxsplit=1)
        string = string.strip()
        file_type = file_type.strip().lower()
    else:
        string = query.query.strip()
        file_type = None

    offset = int(query.offset or 0)
    reply_markup = get_reply_markup(query=string)

    files, next_offset, total = await get_search_results(
        string,
        file_type=file_type,
        max_results=10,
        offset=offset
    )

    for file in files:
        title = file.file_name
        size = get_size(file.file_size)
        f_caption = file.caption
        
        if CUSTOM_FILE_CAPTION:
            try:
                f_caption = CUSTOM_FILE_CAPTION.format(
                    file_name='' if title is None else title,
                    file_size='' if size is None else size,
                    file_caption='' if f_caption is None else f_caption
                )
            except Exception as e:
                f_caption = f_caption if f_caption else f"{file.file_name}"
        
        if f_caption is None:
            f_caption = f"{file.file_name}"
            
        results.append(
            InlineQueryResultCachedDocument(
                title=file.file_name,
                document_file_id=file.file_id,
                caption=f_caption,
                description=f'📦 ꜱɪᴢᴇ: {get_size(file.file_size)}\n🎬 ᴛʏᴘᴇ: {file.file_type}',
                reply_markup=reply_markup
            )
        )

    if results:
        switch_pm_text = f"📁 ʀᴇꜱᴜʟᴛꜱ - {total}"
        if string:
            switch_pm_text += f" ꜰᴏʀ {string}"
            
        
        try:
            await query.answer(
                results=results,
                is_personal=True,
                cache_time=cache_time,
                switch_pm_text=switch_pm_text,
                switch_pm_parameter="start",
                next_offset=str(next_offset) if next_offset else ""
            )
            
        except QueryIdInvalid:
            pass
            
        except Exception as e:
            try:
                await query.answer(
                    results=[],
                    cache_time=0,
                    switch_pm_text=f'❌ ᴇʀʀᴏʀ: {str(e)[:40]}...',
                    switch_pm_parameter="error"
                )
            except:
                pass
    else:
        switch_pm_text = f'❌ ɴᴏ ʀᴇꜱᴜʟᴛꜱ'
        if string:
            switch_pm_text += f' ꜰᴏʀ "{string}"'
            
        
        await query.answer(
            results=[],
            is_personal=True,
            cache_time=cache_time,
            switch_pm_text=switch_pm_text,
            switch_pm_parameter="okay"
        )


def get_reply_markup(query):
    """🔘 ɢᴇɴᴇʀᴀᴛᴇ ʀᴇᴘʟʏ ᴍᴀʀᴋᴜᴘ ꜰᴏʀ ɪɴʟɪɴᴇ ʀᴇꜱᴜʟᴛꜱ"""
    buttons = [
        [
            InlineKeyboardButton('🔄 ꜱᴇᴀʀᴄʜ ᴀɢᴀɪɴ', switch_inline_query_current_chat=query)
        ],
        [
            InlineKeyboardButton('🔍 ᴀᴅᴠᴀɴᴄᴇᴅ ꜱᴇᴀʀᴄʜ', switch_inline_query_current_chat='')
        ]
    ]
    return InlineKeyboardMarkup(buttons)
