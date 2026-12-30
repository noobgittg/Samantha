import logging
import time
from typing import Any, Dict, Tuple

from pyrogram import Client, enums, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from database.users_chats_db import db
from info import ADMINS, BASE_URL, OWNER_ID
from plugins.AI_Feature.Font import Fonts

logger = logging.getLogger(__name__)

# Pending FSM input prompts keyed by owner user_id -> (setting_key, panel_chat_id, panel_msg_id, expires_at)
_PENDING_INPUTS: Dict[int, Tuple[str, int, int, float]] = {}
_PROMPT_TTL_SEC = 180

TOGGLE_SPECS = [
    ("auto_ffilter", "ᴀᴜᴛᴏ-ꜰɪʟᴛᴇʀ"),
    ("imdb", "ɪᴍᴅʙ ᴘᴏꜱᴛᴇʀ"),
    ("spell_check", "ꜱᴘᴇʟʟ ᴄʜᴇᴄᴋ"),
    ("auto_delete", "ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ"),
    ("file_secure", "ᴘʀᴏᴛᴇᴄᴛ ꜰɪʟᴇ"),
    ("single_button", "ꜱɪɴɢʟᴇ ʙᴛɴ"),
    ("botpm_mode", "ᴘᴍ ꜱᴇɴᴅ ᴍᴏᴅᴇ"),
    ("is_shortlink", "ꜱʜᴏʀᴛʟɪɴᴋ"),
    ("is_verify", "ᴠᴇʀɪꜰʏ ɢᴀᴛᴇ"),
    ("stream_watch", "ᴡᴀᴛᴄʜ & ᴅʟ"),
    ("welcome_msg", "ᴡᴇʟᴄᴏᴍᴇ ᴍꜱɢ"),
    ("no_results_msg", "ɴᴏ-ʀᴇꜱᴜʟᴛ ʟᴏɢ"),
    ("maintenance_mode", "ᴍᴀɪɴᴛᴇɴᴀɴᴄᴇ"),
    ("use_caption_filter", "ᴄᴀᴘᴛɪᴏɴ ꜰɪʟᴛᴇʀ"),
    ("log_channel_alerts", "ʟᴏɢ ᴀʟᴇʀᴛꜱ"),
]

VALUE_SPECS = {
    "max_btn": ("ᴍᴀx ʙᴜᴛᴛᴏɴꜱ", "int", [6, 8, 10, 12, 16, 20]),
    "cache_ttl": ("ᴄᴀᴄʜᴇ ᴛᴛʟ (ꜱ)", "int", [60, 180, 300, 600, 1800]),
    "auto_delete_sec": ("ᴅᴇʟᴇᴛᴇ ᴛɪᴍᴇ (ꜱ)", "int", [60, 300, 600, 900, 1800]),
    "floodwait_max_sec": ("ꜰʟᴏᴏᴅ ᴍᴀx (ꜱ)", "int", [5, 10, 15, 20]),
    "watch_chunk_kb": ("ᴄʜᴜɴᴋ ꜱɪᴢᴇ (ᴋʙ)", "int", [256, 512, 1024, 2048]),
    "base_url": ("ʙᴀꜱᴇ ᴜʀʟ", "str", []),
    "shortlink_url": ("ꜱʜᴏʀᴛʟɪɴᴋ ʜᴏꜱᴛ", "str", []),
    "custom_caption": ("ᴄᴜꜱᴛᴏᴍ ᴄᴀᴘᴛɪᴏɴ", "str", []),
}


def _sc(text: str) -> str:
    return Fonts.smallcap(str(text))


def _owner_set() -> set[int]:
    owners = {int(x) for x in (OWNER_ID or []) if isinstance(x, int) or str(x).lstrip("-").isdigit()}
    if not owners and ADMINS:
        for a in ADMINS:
            if isinstance(a, int):
                owners.add(a)
                break
    return owners


def is_owner(user_id: Any) -> bool:
    if user_id is None:
        return False
    try:
        return int(user_id) in _owner_set()
    except (TypeError, ValueError):
        return False


def _invalidate_caches():
    try:
        from plugins.core_cache import invalidate_admin_settings, invalidate_html_cache
        invalidate_admin_settings()
        invalidate_html_cache()
    except Exception:
        pass
    try:
        from utils import temp
        temp.ADMIN_SETTINGS = None
    except Exception:
        pass


def _render_main_panel(cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    active_toggles = sum(1 for k, _ in TOGGLE_SPECS if cfg.get(k))
    base_display = cfg.get("base_url") or BASE_URL or "ᴜɴꜱᴇᴛ"
    text = (
        f"⚙️ <b>ᴏᴡɴᴇʀ ᴍᴇɢᴀ ᴀᴅᴍɪɴ ꜱᴇᴛᴛɪɴɢꜱ</b>\n\n"
        f"• 🎛 <b>ᴀᴄᴛɪᴠᴇ ᴛᴏɢɢʟᴇꜱ:</b> <code>{active_toggles}/{len(TOGGLE_SPECS)}</code>\n"
        f"• 📦 <b>ᴍᴀx ʙᴛɴ:</b> <code>{cfg.get('max_btn', 10)}</code> | <b>ᴄᴀᴄʜᴇ ᴛᴛʟ:</b> <code>{cfg.get('cache_ttl', 300)}s</code>\n"
        f"• ⏱ <b>ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ:</b> <code>{cfg.get('auto_delete_sec', 600)}s</code> | <b>ꜰʟᴏᴏᴅ ᴄᴀᴘ:</b> <code>{cfg.get('floodwait_max_sec', 20)}s</code>\n"
        f"• 🎬 <b>ᴄʜᴜɴᴋ:</b> <code>{cfg.get('watch_chunk_kb', 512)} KB</code> | <b>ᴜʀʟ:</b> <code>{str(base_display)[:42]}</code>\n\n"
        f"🔧 <i>ᴛᴀᴘ ᴀɴʏ ꜱᴇᴛᴛɪɴɢ ᴛᴏ ᴛᴏɢɢʟᴇ ᴏʀ ᴄᴜꜱᴛᴏᴍɪᴢᴇ ʟɪᴠᴇ:</i>"
    )

    rows = []
    for idx in range(0, len(TOGGLE_SPECS), 2):
        pair = TOGGLE_SPECS[idx : idx + 2]
        row = []
        for key, label in pair:
            on = bool(cfg.get(key, False))
            state_badge = "✅ ᴏɴ" if on else "❌ ᴏꜰꜰ"
            row.append(InlineKeyboardButton(f"{label}: {state_badge}", callback_data=f"admset#tog#{key}"))
        rows.append(row)

    rows.append([
        InlineKeyboardButton("🎛 ʟɪᴍɪᴛꜱ & ᴛɪᴍᴇᴏᴜᴛꜱ", callback_data="admset#menu#limits"),
        InlineKeyboardButton("📝 ᴜʀʟ & ᴛᴇxᴛ", callback_data="admset#menu#texts"),
    ])
    rows.append([
        InlineKeyboardButton("🧹 ᴄʟᴇᴀʀ ᴄᴀᴄʜᴇ", callback_data="admset#act#clearcache"),
        InlineKeyboardButton("📦 ᴅʙ ʜᴇᴀʟᴛʜ", callback_data="admset#act#dbping"),
    ])
    rows.append([
        InlineKeyboardButton("🔄 ʀᴇꜰʀᴇꜱʜ", callback_data="admset#act#refresh"),
        InlineKeyboardButton("⚠️ ʀᴇꜱᴇᴛ ᴅᴇꜰᴀᴜʟᴛ", callback_data="admset#act#resetconfirm"),
        InlineKeyboardButton("❌ ᴄʟᴏꜱᴇ", callback_data="admset#act#close"),
    ])
    return text, InlineKeyboardMarkup(rows)


def _render_limits_panel(cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    text = (
        "🎛 <b>ʟɪᴍɪᴛꜱ, ᴛɪᴍᴇᴏᴜᴛꜱ & ᴄʜᴜɴᴋꜱ</b>\n\n"
        f"• <b>ᴍᴀx ʙᴜᴛᴛᴏɴꜱ:</b> <code>{cfg.get('max_btn', 10)}</code>\n"
        f"• <b>ᴄᴀᴄʜᴇ ᴛᴛʟ:</b> <code>{cfg.get('cache_ttl', 300)}s</code>\n"
        f"• <b>ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ:</b> <code>{cfg.get('auto_delete_sec', 600)}s</code>\n"
        f"• <b>ꜰʟᴏᴏᴅᴡᴀɪᴛ ᴍᴀx:</b> <code>{cfg.get('floodwait_max_sec', 20)}s</code>\n"
        f"• <b>ꜱᴛʀᴇᴀᴍ ᴄʜᴜɴᴋ:</b> <code>{cfg.get('watch_chunk_kb', 512)} KB</code>\n\n"
        "🔧 <i>ꜱᴇʟᴇᴄᴛ ᴀ ᴘᴀʀᴀᴍᴇᴛᴇʀ ᴛᴏ ᴀᴅᴊᴜꜱᴛ:</i>"
    )
    rows = [
        [
            InlineKeyboardButton("ᴍᴀx ʙᴛɴ", callback_data="admset#edit#max_btn"),
            InlineKeyboardButton("ᴄᴀᴄʜᴇ ᴛᴛʟ", callback_data="admset#edit#cache_ttl"),
        ],
        [
            InlineKeyboardButton("ᴀᴜᴛᴏ-ᴅᴇʟᴇᴛᴇ", callback_data="admset#edit#auto_delete_sec"),
            InlineKeyboardButton("ꜰʟᴏᴏᴅ ᴄᴀᴘ", callback_data="admset#edit#floodwait_max_sec"),
        ],
        [
            InlineKeyboardButton("ᴡᴀᴛᴄʜ ᴄʜᴜɴᴋ ᴋʙ", callback_data="admset#edit#watch_chunk_kb"),
            InlineKeyboardButton("◀️ ʙᴀᴄᴋ", callback_data="admset#act#refresh"),
        ],
    ]
    return text, InlineKeyboardMarkup(rows)


def _render_texts_panel(cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    cap_preview = (cfg.get("custom_caption") or "").replace("\n", " ")[:48] or "ᴅᴇꜰᴀᴜʟᴛ"
    text = (
        "📝 <b>ᴜʀʟ, ᴄᴀᴘᴛɪᴏɴ & ꜱʜᴏʀᴛʟɪɴᴋ ᴄᴜꜱᴛᴏᴍɪꜱᴀᴛɪᴏɴ</b>\n\n"
        f"• <b>ʙᴀꜱᴇ ᴜʀʟ:</b> <code>{cfg.get('base_url') or 'ᴜɴꜱᴇᴛ'}</code>\n"
        f"• <b>ꜱʜᴏʀᴛʟɪɴᴋ:</b> <code>{cfg.get('shortlink_url') or 'ᴜɴꜱᴇᴛ'}</code>\n"
        f"• <b>ᴄᴀᴘᴛɪᴏɴ:</b> <code>{cap_preview}</code>\n\n"
        "🔧 <i>ᴛᴀᴘ ᴀ ꜰɪᴇʟᴅ ᴛᴏ ᴜᴘᴅᴀᴛᴇ ɪᴛ ɪɴ ᴅʙ:</i>"
    )
    rows = [
        [InlineKeyboardButton("🌐 ꜱᴇᴛ ʙᴀꜱᴇ ᴜʀʟ", callback_data="admset#edit#base_url")],
        [InlineKeyboardButton("🔗 ꜱᴇᴛ ꜱʜᴏʀᴛʟɪɴᴋ ʜᴏꜱᴛ", callback_data="admset#edit#shortlink_url")],
        [InlineKeyboardButton("✏️ ꜱᴇᴛ ᴄᴜꜱᴛᴏᴍ ᴄᴀᴘᴛɪᴏɴ", callback_data="admset#edit#custom_caption")],
        [InlineKeyboardButton("◀️ ʙᴀᴄᴋ", callback_data="admset#act#refresh")],
    ]
    return text, InlineKeyboardMarkup(rows)


def _render_edit_panel(key: str, cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    label, kind, presets = VALUE_SPECS[key]
    current = cfg.get(key, "")
    text = (
        f"✏️ <b>ᴇᴅɪᴛ {label}</b>\n\n"
        f"• <b>ᴄᴜʀʀᴇɴᴛ ᴠᴀʟᴜᴇ:</b> <code>{str(current)[:120] or 'ᴜɴꜱᴇᴛ'}</code>\n"
    )
    rows = []
    if presets:
        preset_btns = [
            InlineKeyboardButton(str(p), callback_data=f"admset#set#{key}#{p}")
            for p in presets
        ]
        for i in range(0, len(preset_btns), 3):
            rows.append(preset_btns[i : i + 3])
        text += "\n🔘 <i>ᴘɪᴄᴋ ᴀ ᴘʀᴇꜱᴇᴛ ᴏʀ ᴛᴀᴘ ᴄᴜꜱᴛᴏᴍ ɪɴᴘᴜᴛ:</i>"
    else:
        text += "\n💬 <i>ᴛᴀᴘ ᴇɴᴛᴇʀ ɴᴇᴡ ᴠᴀʟᴜᴇ ᴛᴏ ꜱᴇɴᴅ ᴛᴇxᴛ ɪɴ ᴄʜᴀᴛ:</i>"

    rows.append([InlineKeyboardButton("⌨️ ᴇɴᴛᴇʀ ᴄᴜꜱᴛᴏᴍ ᴠᴀʟᴜᴇ", callback_data=f"admset#prompt#{key}")])
    if kind == "str":
        rows.append([InlineKeyboardButton("🧹 ᴄʟᴇᴀʀ ᴠᴀʟᴜᴇ", callback_data=f"admset#set#{key}#__CLEAR__")])
    back_target = "admset#menu#limits" if kind == "int" else "admset#menu#texts"
    rows.append([InlineKeyboardButton("◀️ ʙᴀᴄᴋ", callback_data=back_target)])
    return text, InlineKeyboardMarkup(rows)


@Client.on_message(filters.command(["adminsettings", "ownersettings"]) & filters.incoming)
async def adminsettings_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else None
    if not is_owner(uid):
        logger.warning(f"🚫 ᴜɴᴀᴜᴛʜᴏʀɪᴢᴇᴅ /adminsettings ɪɢɴᴏʀᴇᴅ | uid={uid}")
        return
    cfg = await db.get_admin_settings(force_refresh=True)
    text, markup = _render_main_panel(cfg)
    await message.reply_text(
        text,
        reply_markup=markup,
        parse_mode=enums.ParseMode.HTML,
        disable_web_page_preview=True,
        quote=True,
    )
    logger.info(f"⚙️ /adminsettings ᴏᴘᴇɴᴇᴅ | uid={uid}")


@Client.on_callback_query(filters.regex(r"^admset#"))
async def adminsettings_cb(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else None
    if not is_owner(uid):
        logger.warning(f"🚫 ᴜɴᴀᴜᴛʜᴏʀɪᴢᴇᴅ admset ᴄᴀʟʟʙᴀᴄᴋ ɪɢɴᴏʀᴇᴅ | uid={uid}")
        return

    parts = query.data.split("#")
    action = parts[1] if len(parts) > 1 else "act"

    if action == "tog" and len(parts) >= 3:
        key = parts[2]
        cfg = await db.get_admin_settings()
        if key not in dict(TOGGLE_SPECS):
            return await query.answer("❌ ᴜɴᴋɴᴏᴡɴ ꜱᴇᴛᴛɪɴɢ", show_alert=True)
        new_val = not bool(cfg.get(key, False))
        cfg = await db.update_admin_setting(key, new_val)
        _invalidate_caches()
        text, markup = _render_main_panel(cfg)
        await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
        await query.answer(f"✅ {key} -> {'ON' if new_val else 'OFF'}")
        logger.info(f"🔧 ᴀᴅᴍɪɴ ᴛᴏɢɢʟᴇ | uid={uid} key={key} val={new_val}")
        return

    if action == "menu" and len(parts) >= 3:
        sub = parts[2]
        cfg = await db.get_admin_settings()
        if sub == "limits":
            text, markup = _render_limits_panel(cfg)
        else:
            text, markup = _render_texts_panel(cfg)
        await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
        await query.answer()
        return

    if action == "edit" and len(parts) >= 3:
        key = parts[2]
        if key not in VALUE_SPECS:
            return await query.answer("❌ ᴜɴᴋɴᴏᴡɴ ᴋᴇʏ", show_alert=True)
        cfg = await db.get_admin_settings()
        text, markup = _render_edit_panel(key, cfg)
        await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
        await query.answer()
        return

    if action == "set" and len(parts) >= 4:
        key = parts[2]
        raw_val = parts[3]
        if key not in VALUE_SPECS:
            return await query.answer("❌ ɪɴᴠᴀʟɪᴅ ᴋᴇʏ", show_alert=True)
        _, kind, _ = VALUE_SPECS[key]
        val: Any = "" if raw_val == "__CLEAR__" else raw_val
        if kind == "int":
            try:
                val = int(raw_val)
            except ValueError:
                return await query.answer("❌ ɪɴᴠᴀʟɪᴅ ɴᴜᴍʙᴇʀ", show_alert=True)
        cfg = await db.update_admin_setting(key, val)
        _invalidate_caches()
        text, markup = _render_edit_panel(key, cfg)
        await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
        await query.answer(f"✅ {key} ᴜᴘᴅᴀᴛᴇᴅ")
        logger.info(f"🔧 ᴀᴅᴍɪɴ ᴠᴀʟᴜᴇ | uid={uid} key={key} val={val}")
        return

    if action == "prompt" and len(parts) >= 3:
        key = parts[2]
        if key not in VALUE_SPECS:
            return await query.answer("❌ ɪɴᴠᴀʟɪᴅ ᴋᴇʏ", show_alert=True)
        label, kind, _ = VALUE_SPECS[key]
        _PENDING_INPUTS[int(uid)] = (key, query.message.chat.id, query.message.id, time.time() + _PROMPT_TTL_SEC)
        cancel_kb = InlineKeyboardMarkup([[InlineKeyboardButton("❌ ᴄᴀɴᴄᴇʟ ɪɴᴘᴜᴛ", callback_data=f"admset#cancelinput#{key}")]])
        await query.message.edit_text(
            f"⌨️ <b>ꜱᴇɴᴅ ɴᴇᴡ ᴠᴀʟᴜᴇ ꜰᴏʀ {label}</b>\n\n"
            f"• ᴛʏᴘᴇ: <code>{kind}</code>\n"
            f"• ꜱᴇɴᴅ ʏᴏᴜʀ ᴍᴇꜱꜱᴀɢᴇ ɴᴏᴡ (ᴛɪᴍᴇᴏᴜᴛ 180ꜱ).",
            reply_markup=cancel_kb,
            parse_mode=enums.ParseMode.HTML,
        )
        await query.answer("⌨️ ꜱᴇɴᴅ ᴛʜᴇ ɴᴇᴡ ᴠᴀʟᴜᴇ ɪɴ ᴄʜᴀᴛ")
        return

    if action == "cancelinput":
        _PENDING_INPUTS.pop(int(uid), None)
        key = parts[2] if len(parts) >= 3 and parts[2] in VALUE_SPECS else None
        cfg = await db.get_admin_settings()
        text, markup = _render_edit_panel(key, cfg) if key else _render_main_panel(cfg)
        await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
        await query.answer("🛑 ᴄᴀɴᴄᴇʟʟᴇᴅ")
        return

    if action == "act":
        sub = parts[2] if len(parts) >= 3 else "refresh"
        if sub == "close":
            _PENDING_INPUTS.pop(int(uid), None)
            await query.message.delete()
            return await query.answer()
        if sub == "clearcache":
            _invalidate_caches()
            try:
                from database.ia_filterdb import clear_cache
                await clear_cache()
            except Exception:
                pass
            cfg = await db.get_admin_settings(force_refresh=True)
            text, markup = _render_main_panel(cfg)
            await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
            await query.answer("🧹 ᴄᴀᴄʜᴇ ᴄʟᴇᴀʀᴇᴅ!", show_alert=True)
            logger.info(f"🧹 ᴀᴅᴍɪɴ ᴄʟᴇᴀʀᴇᴅ ᴄᴀᴄʜᴇ | uid={uid}")
            return
        if sub == "dbping":
            t0 = time.perf_counter()
            ok = await db.ping()
            ms = round((time.perf_counter() - t0) * 1000, 2)
            await query.answer(f"📦 ᴅʙ: {'✅ ᴏᴋ' if ok else '❌ ᴅᴏᴡɴ'} ({ms} ms)", show_alert=True)
            return
        if sub == "resetconfirm":
            kb = InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ ᴄᴏɴꜰɪʀᴍ ʀᴇꜱᴇᴛ", callback_data="admset#act#resetdo"),
                InlineKeyboardButton("❌ ᴄᴀɴᴄᴇʟ", callback_data="admset#act#refresh"),
            ]])
            await query.message.edit_text("⚠️ <b>ʀᴇꜱᴇᴛ ᴀʟʟ ᴀᴅᴍɪɴ ꜱᴇᴛᴛɪɴɢꜱ ᴛᴏ ᴅᴇꜰᴀᴜʟᴛꜱ?</b>", reply_markup=kb, parse_mode=enums.ParseMode.HTML)
            await query.answer()
            return
        if sub == "resetdo":
            cfg = await db.reset_admin_settings()
            _invalidate_caches()
            text, markup = _render_main_panel(cfg)
            await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
            await query.answer("✅ ꜱᴇᴛᴛɪɴɢꜱ ʀᴇꜱᴇᴛ!", show_alert=True)
            logger.info(f"🔄 ᴀᴅᴍɪɴ ʀᴇꜱᴇᴛ ꜱᴇᴛᴛɪɴɢꜱ | uid={uid}")
            return
        cfg = await db.get_admin_settings(force_refresh=True)
        text, markup = _render_main_panel(cfg)
        await query.message.edit_text(text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
        await query.answer("🔄 ʀᴇꜰʀᴇꜱʜᴇᴅ")


def _has_pending_owner_input(_, __, message: Message) -> bool:
    if not message.from_user:
        return False
    uid = message.from_user.id
    entry = _PENDING_INPUTS.get(uid)
    if not entry:
        return False
    if time.time() > entry[3]:
        _PENDING_INPUTS.pop(uid, None)
        return False
    return is_owner(uid) and bool(message.text) and not message.text.startswith("/")


@Client.on_message(filters.create(_has_pending_owner_input) & filters.incoming, group=-1)
async def adminsettings_fsm_input(client: Client, message: Message):
    uid = message.from_user.id
    entry = _PENDING_INPUTS.pop(uid, None)
    if not entry:
        return
    key, panel_chat_id, panel_msg_id, _ = entry
    _, kind, _ = VALUE_SPECS[key]
    raw = (message.text or "").strip()

    if kind == "int":
        try:
            val = int(raw)
        except ValueError:
            await message.reply_text("❌ ᴇxᴘᴇᴄᴛᴇᴅ ᴀ ᴠᴀʟɪᴅ ɪɴᴛᴇɢᴇʀ.", quote=True)
            return
        bounds = {
            "max_btn": (2, 30),
            "cache_ttl": (10, 86400),
            "auto_delete_sec": (30, 86400),
            "floodwait_max_sec": (1, 20),
            "watch_chunk_kb": (64, 4096),
        }
        lo, hi = bounds.get(key, (1, 100000))
        val = max(lo, min(hi, val))
    else:
        if key == "base_url" and raw and not raw.startswith(("http://", "https://")):
            await message.reply_text("❌ ʙᴀꜱᴇ_ᴜʀʟ ᴍᴜꜱᴛ ꜱᴛᴀʀᴛ ᴡɪᴛʜ http:// ᴏʀ https://", quote=True)
            return
        val = raw.rstrip("/") if key == "base_url" else raw

    cfg = await db.update_admin_setting(key, val)
    _invalidate_caches()
    text, markup = _render_edit_panel(key, cfg)
    try:
        await client.edit_message_text(panel_chat_id, panel_msg_id, text, reply_markup=markup, parse_mode=enums.ParseMode.HTML, disable_web_page_preview=True)
    except Exception:
        pass
    await message.reply_text(f"✅ ᴜᴘᴅᴀᴛᴇᴅ <code>{key}</code> = <code>{str(val)[:100]}</code>", parse_mode=enums.ParseMode.HTML, quote=True)
    logger.info(f"🔧 ᴀᴅᴍɪɴ ꜰꜱᴍ ꜱᴇᴛ | uid={uid} key={key}")
    message.stop_propagation()
