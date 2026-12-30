"""Bot UI message templates in concise small-caps style (max 1 short emoji per line)."""

from plugins.core_style import to_smallcaps


def _sc(text: str) -> str:
    return to_smallcaps(text)


class script(object):
    START_TXT = _sc(
        "<b>Hello {},\n"
        "🚀 My name is <a href=https://t.me/{}>{}</a> — fast movie search bot.</b>"
    )

    HELP_TXT = _sc(
        "<b>🔧 Hey {},\n"
        "Here is the help menu for bot commands.</b>"
    )

    ABOUT_TXT = _sc(
        "<b>📦 Bot Details ({})</b>\n"
        "• Creator: <a href=https://t.me/NANDAN_REIGNS>Nandan Reigns</a>\n"
        "• Runtime: Python 3.12\n"
        "• Database: MongoDB\n"
        "• Host: Koyeb Free Tier"
    )

    SOURCE_TXT = _sc(
        "<b>📦 Source Info</b>\n"
        "• Open source Telegram filter bot\n"
        "• Repo: <a href=\"https://github.com/Joelkb/DQ-The-File-Donor\">GitHub</a>\n"
        "• Dev: <a href=\"https://t.me/creatorbeatz\">Joel TgX</a>"
    )

    SPOLL_NOT_FND = _sc(
        "<blockquote>⚠️ No matches found</blockquote>\n"
        "Check the spelling tips below and try again."
    )

    ENG_SPELL = _sc(
        "📌 Please note:\n"
        "1. Ask using correct spelling.\n"
        "2. Only request released OTT movies."
    )

    MAL_SPELL = (
        "📌 ദയവായി താഴെ ശ്രദ്ധിക്കുക:\n"
        "1. ശരിയായ അക്ഷരവിന്യാസത്തിൽ ചോദിക്കുക.\n"
        "2. OTT പ്ലാറ്റ്‌ഫോമുകളിൽ റിലീസ് ചെയ്യാത്ത സിനിമകൾ ചോദിക്കരുത്."
    )

    HIN_SPELL = (
        "📌 कृपया नीचे ध्यान दें:\n"
        "1. सही वर्तनी में पूछें।\n"
        "2. उन फिल्मों के बारे में न पूछें जो OTT पर रिलीज़ नहीं हुई हैं।"
    )

    TAM_SPELL = (
        "📌 கீழே கவனிக்கவும்:\n"
        "1. சரியான எழுத்துப்பிழையில் கேளுங்கள்.\n"
        "2. வெளியாகாத திரைப்படங்களை கேட்காதீர்கள்."
    )

    CHK_MOV_ALRT = _sc("📦 Checking database for your file...")

    DONATE_TXT = _sc(
        "<b>✅ Support This Project</b>\n"
        "Every contribution keeps the server online.\n"
        "📦 UPI ID: <code>nandureigns06@axl</code>\n"
        "Thank you for your support."
    )

    OLD_MES = _sc("⚠️ This message is expired. Please send your request again.")

    MOV_NT_FND = _sc(
        "<b>❌ Not yet released or indexed in database.</b>\n"
        "<blockquote>Report to admin: <a href=\"https://t.me/im_goutham_josh\">@im_goutham_josh</a></blockquote>"
    )

    DMCA_TXT = _sc(
        "<b>⚠️ DMCA Notice</b>\n"
        "We respond promptly to valid copyright takedown requests.\n"
        "<blockquote>Contact: dmcarexie@proton.me</blockquote>"
    )

    MANUELFILTER_TXT = _sc(
        "<b>🔧 Manual Filters</b>\n"
        "Set custom replies for keywords in your group.\n"
        "• /filter - <code>Add a filter</code>\n"
        "• /filters - <code>List chat filters</code>\n"
        "• /del - <code>Delete a filter</code>\n"
        "• /delall - <code>Clear all filters (owner)</code>"
    )

    BUTTON_TXT = _sc(
        "<b>🔧 Filter Buttons</b>\n"
        "Supports URL and alert inline buttons with text.\n"
        "• URL: <code>[Label](buttonurl:https://t.me/KnMoviez)</code>\n"
        "• Alert: <code>[Label](buttonalert:Alert text)</code>"
    )

    AUTOFILTER_TXT = _sc(
        "<b>📦 Auto Filter</b>\n"
        "1. Add me as admin in your channel or group.\n"
        "2. Forward the last post to index files.\n"
        "3. Use /connect and /settings in PM to customize."
    )

    CONNECTION_TXT = _sc(
        "<b>🔧 Connections</b>\n"
        "Manage group filters cleanly from bot PM.\n"
        "• /connect - <code>Link chat to PM</code>\n"
        "• /disconnect - <code>Unlink chat</code>\n"
        "• /connections - <code>List linked chats</code>"
    )

    EXTRAMOD_TXT = _sc(
        "<b>📦 Extra Modules</b>\n"
        "• /id - <code>Get user or chat ID</code>\n"
        "• /info - <code>Get user profile info</code>\n"
        "• /imdb - <code>Fetch IMDb details</code>\n"
        "• /search - <code>Search movie metadata</code>"
    )

    ADMIN_TXT = _sc(
        "<b>🔧 Admin & Owner Commands</b>\n"
        "• /adminsettings - <code>Owner runtime panel</code>\n"
        "• /logs - <code>Fetch rotating logs (owner)</code>\n"
        "• /broadcast - <code>Broadcast to users (owner)</code>\n"
        "• /grp_broadcast - <code>Broadcast to groups (owner)</code>\n"
        "• /stats - <code>Database & cache status</code>\n"
        "• /delete - <code>Delete replied file</code>\n"
        "• /deletefiles - <code>Purge files by keyword</code>\n"
        "• /users - <code>List users</code>\n"
        "• /chats - <code>List chats</code>\n"
        "• /leave - <code>Leave a chat</code>\n"
        "• /disable - <code>Disable a chat</code>\n"
        "• /enable - <code>Re-enable a chat</code>\n"
        "• /ban - <code>Ban a user</code>\n"
        "• /unban - <code>Unban a user</code>\n"
        "• /channel - <code>List indexed channels</code>\n"
        "• /gfilter - <code>Add global filter</code>\n"
        "• /gfilters - <code>List global filters</code>\n"
        "• /delg - <code>Delete global filter</code>\n"
        "• /delallg - <code>Clear all global filters</code>"
    )

    STATUS_TXT = _sc(
        "<b>📦 Bot & Database Status</b>\n"
        "• Total Files: <code>{}</code>\n"
        "• Users: <code>{}</code> | Chats: <code>{}</code>\n"
        "• Primary DB: <code>{}</code> files | <code>{} MB</code> used | <code>{} MB</code> free\n"
        "• Secondary DB: <code>{}</code> files | <code>{} MB</code> used | <code>{} MB</code> free"
    )

    LOG_TEXT_G = _sc(
        "📦 #NewGroup\n"
        "Group: {} (<code>{}</code>)\n"
        "Members: <code>{}</code> | Added by: {}"
    )

    LOG_TEXT_P = _sc(
        "📦 #NewUser\n"
        "ID: <code>{}</code> | Name: {}"
    )

    ALRT_TXT = _sc("⚠️ Hello {}, this is not your movie request.")

    OLD_ALRT_TXT = _sc("⚠️ Hey {}, this message expired. Please search again.")

    CUDNT_FND = _sc("⚠️ No exact match for {}. Did you mean one of these?")

    I_CUDNT = _sc(
        "<b>❌ No files found for {}</b>\n"
        "Check spelling on Google and follow:\n"
        "• Movie: <code>Sita Ramam 2022</code>\n"
        "• Series: <code>Loki S01E04</code>"
    )

    I_CUD_NT = _sc("❌ Could not find {}. Check spelling on Google or IMDb.")

    MVE_NT_FND = _sc("❌ Movie not found in database.")

    TOP_ALRT_MSG = _sc("📦 Checking database...")

    MELCOW_ENG = _sc("<b>✅ Hello {}, welcome to {}</b>")

    OWNER_INFO = _sc(
        "<b>🔧 Owner Details</b>\n"
        "• Name: Joel Kurian Biju\n"
        "• Username: @creatorbeatz\n"
        "• Contact: <a href='https://t.me/creatorbeatz'>Direct PM</a>"
    )

    REQINFO = _sc(
        "⚠️ Info:\n"
        "This message auto-deletes after 10 mins.\n"
        "Use next page if your file is not listed."
    )

    MINFO = _sc(
        "📦 Movie Request Format:\n"
        "Type exact movie name and year.\n"
        "Example: Uncharted 2022"
    )

    SINFO = _sc(
        "📦 Series Request Format:\n"
        "Type series name with season/episode.\n"
        "Example: Loki S01E01"
    )

    NORSLTS = _sc(
        "⚠️ #NoResults\n"
        "ID: <b>{}</b>\n"
        "Name: <b>{}</b>\n"
        "Query: <b>{}</b>"
    )

    CAPTION = _sc(
        "<b>{file_name}</b>\n"
        "📦 Size: {file_size}\n"
        "🚀 Updates: <a href=\"https://t.me/KnMoviez\">KnMoviez</a>"
    )

    IMDB_TEMPLATE_TXT = _sc(
        "<b>📦 Query:</b> {query}\n"
        "<b>✅ Title:</b> <a href={url}>{title}</a>\n"
        "• Genres: {genres}\n"
        "• Year: <a href={url}/releaseinfo>{year}</a>"
    )

    ALL_FILTERS = _sc("<b>🔧 Hey {}, choose a filter module below.</b>")

    GFILTER_TXT = _sc(
        "<b>🔧 Global Filters</b>\n"
        "Admin-defined replies active across all groups.\n"
        "• /gfilter - <code>Add global filter</code>\n"
        "• /gfilters - <code>List global filters</code>\n"
        "• /delg - <code>Delete global filter</code>\n"
        "• /delallg - <code>Clear all global filters</code>"
    )

    FILE_STORE_TXT = _sc(
        "<b>📦 File Store</b>\n"
        "Create shareable links for single or batch files.\n"
        "• /batch - <code>Batch link</code>\n"
        "• /link - <code>Single file link</code>\n"
        "• /pbatch - <code>Protected batch link</code>\n"
        "• /plink - <code>Protected single link</code>"
    )

    RESTART_TXT = _sc(
        "<b>🚀 Bot Restarted</b>\n"
        "• Date: <code>{}</code>\n"
        "• Time: <code>{}</code>\n"
        "• Zone: <code>Asia/Kolkata</code>\n"
        "• Status: <code>v2.8 [Hardened]</code>"
    )
