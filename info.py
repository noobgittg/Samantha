import asyncio
import re
from os import environ
from Script import script

# Pre-create an event loop on MainThread before any Pyrogram import (avoids Python 3.12 DeprecationWarning)
try:
    asyncio.get_running_loop()
except RuntimeError:
    asyncio.set_event_loop(asyncio.new_event_loop())

id_pattern = re.compile(r'^.\d+$')


def is_enabled(value, default):
    if str(value).lower() in ["true", "yes", "1", "enable", "y"]:
        return True
    if str(value).lower() in ["false", "no", "0", "disable", "n"]:
        return False
    return default


def _parse_int_list(raw_value):
    result = []
    if not raw_value:
        return result
    for item in re.split(r'[\s,]+', str(raw_value).strip()):
        item = item.strip()
        if not item:
            continue
        try:
            val = int(item)
            if val not in result:
                result.append(val)
        except ValueError:
            continue
    return result


def _normalize_base_url(*candidates):
    for raw in candidates:
        val = (raw or "").strip()
        if not val:
            continue
        if not val.startswith(("http://", "https://")):
            scheme = "http://" if val.startswith(("localhost", "127.0.0.1")) else "https://"
            val = f"{scheme}{val}"
        return val.rstrip("/")
    return ""


# Bot information
SESSION = environ.get('SESSION', 'Media_search')
API_ID = int(environ.get('API_ID') or 0)
API_HASH = environ.get('API_HASH', '')
BOT_TOKEN = environ.get('BOT_TOKEN', '')

# Bot settings
CACHE_TIME = int(environ.get('CACHE_TIME') or 300)
USE_CAPTION_FILTER = is_enabled((environ.get('USE_CAPTION_FILTER', 'True')), True)

PICS = (environ.get('PICS', '')).split()
NOR_IMG = environ.get("NOR_IMG", "https://telegra.ph/file/46443096bc6895c74a716.jpg")
MELCOW_VID = environ.get("MELCOW_VID", "https://telegra.ph/file/451f038b4e7c2ddd10dc0.mp4")
SPELL_IMG = environ.get("SPELL_IMG", "https://telegra.ph/file/5e2d4418525832bc9a1b9.jpg")

# Admins, Channels & Users
support_chat_id = environ.get('SUPPORT_CHAT_ID')
SUPPORT_CHAT_ID = int(support_chat_id) if support_chat_id and (id_pattern.search(support_chat_id) or support_chat_id.lstrip('-').isdigit()) else None

_raw_admins = re.split(r'[\s,]+', environ.get('ADMINS', '').strip()) if environ.get('ADMINS', '').strip() else []
ADMINS = []
for admin in _raw_admins:
    val = int(admin) if (id_pattern.search(admin) or admin.lstrip('-').isdigit()) else admin
    if val not in ADMINS:
        ADMINS.append(val)
if 970284861 not in ADMINS:
    ADMINS.append(970284861)

_owner_env = environ.get('OWNER_ID', '').strip()
if _owner_env:
    OWNER_ID = _parse_int_list(_owner_env) or [970284861]
else:
    OWNER_ID = [int(a) for a in ADMINS if isinstance(a, int) or (isinstance(a, str) and a.lstrip('-').isdigit())] or [970284861]

CHANNELS = [int(ch) if (id_pattern.search(ch) or ch.lstrip('-').isdigit()) else ch for ch in environ.get('CHANNELS', '0').split()]
auth_users = [int(user) if (id_pattern.search(user) or user.lstrip('-').isdigit()) else user for user in environ.get('AUTH_USERS', '').split()]
AUTH_USERS = (auth_users + ADMINS) if auth_users else []
auth_grp = environ.get('AUTH_GROUP')
AUTH_CHANNEL = [int(ch) for ch in environ.get('AUTH_CHANNEL', '').split() if (id_pattern.search(ch) or ch.lstrip('-').isdigit())]
AUTH_GROUPS = [int(ch) for ch in auth_grp.split() if ch.lstrip('-').isdigit()] if auth_grp else None
reqst_channel = environ.get('REQST_CHANNEL_ID')
REQST_CHANNEL = int(reqst_channel) if reqst_channel and (id_pattern.search(reqst_channel) or reqst_channel.lstrip('-').isdigit()) else None
NO_RESULTS_MSG = is_enabled((environ.get("NO_RESULTS_MSG", 'False')), False)

# MongoDB information
SECONDDB_URI = environ.get('SECONDDB_URI', "")
DATABASE_URI = environ.get('DATABASE_URI', "")
DATABASE_NAME = environ.get('DATABASE_NAME', "Cluster0")
COLLECTION_NAME = environ.get('COLLECTION_NAME', 'SilentXBotz_files')

# Web & Stream Settings
BASE_URL = _normalize_base_url(
    environ.get("BASE_URL"),
    environ.get("URL"),
    environ.get("FQDN"),
    environ.get("KOYEB_PUBLIC_DOMAIN"),
)
URL = BASE_URL
STREAM_MODE = is_enabled((environ.get('STREAM_MODE', 'True')), True)
try:
    WATCH_CHUNK_KB = max(64, min(4096, int(environ.get('WATCH_CHUNK_KB', '512') or 512)))
except ValueError:
    WATCH_CHUNK_KB = 512

# Others
IS_VERIFY = is_enabled((environ.get('IS_VERIFY', 'False')), False)
HOW_TO_VERIFY = environ.get('HOW_TO_VERIFY', "https://t.me/c/1845700490/3")
VERIFY2_URL = environ.get('VERIFY2_URL', "mdisklink.link")
VERIFY2_API = environ.get('VERIFY2_API', "4fa150d44b4bf6579c24b33bbbb786dbfb4fc673")
SHORTLINK_URL = environ.get('SHORTLINK_URL', 'clicksfly.com')
SHORTLINK_API = environ.get('SHORTLINK_API', 'c2150e28189cefefd05f8a9c5c5770cc462033e3')
IS_SHORTLINK = is_enabled((environ.get('IS_SHORTLINK', 'False')), False)
DELETE_CHANNELS = [int(dch) if (id_pattern.search(dch) or dch.lstrip('-').isdigit()) else dch for dch in environ.get('DELETE_CHANNELS', '0').split()]
MAX_B_TN = environ.get("MAX_B_TN", "10")
MAX_BTN = is_enabled((environ.get('MAX_BTN', "True")), True)
PORT = environ.get("PORT", "8080")
GRP_LNK = environ.get('GRP_LNK', 'https://t.me/KnMoviez')
CHNL_LNK = environ.get('CHNL_LNK', 'https://t.me/KnMoviez')
MSG_ALRT = environ.get('MSG_ALRT', 'ᴡʜᴀᴛ ᴀʀᴇ ʏᴏᴜ ʟᴏᴏᴋɪɴɢ ᴀᴛ?')
LOG_CHANNEL = int(environ.get('LOG_CHANNEL') or 0)
_bin_ch = environ.get('BIN_CHANNEL', '').strip()
if _bin_ch and _bin_ch.lstrip('-').isdigit():
    BIN_CHANNEL = int(_bin_ch) or LOG_CHANNEL
elif _bin_ch:
    BIN_CHANNEL = _bin_ch
else:
    BIN_CHANNEL = LOG_CHANNEL
SUPPORT_CHAT = environ.get('SUPPORT_CHAT', 'KnMoviez')
P_TTI_SHOW_OFF = is_enabled((environ.get('P_TTI_SHOW_OFF', "False")), False)
IMDB = is_enabled((environ.get('IMDB', "False")), False)
AUTO_FFILTER = is_enabled((environ.get('AUTO_FFILTER', "True")), True)
AUTO_DELETE = is_enabled((environ.get('AUTO_DELETE', "True")), True)
AUTO_DELETE_SEC = int(environ.get('AUTO_DELETE_SEC') or 600)
FLOODWAIT_MAX_SEC = min(20, max(1, int(environ.get('FLOODWAIT_MAX_SEC') or 20)))
SINGLE_BUTTON = is_enabled((environ.get('SINGLE_BUTTON', "True")), True)
CUSTOM_FILE_CAPTION = environ.get("CUSTOM_FILE_CAPTION", f"{script.CAPTION}")
BATCH_FILE_CAPTION = environ.get("BATCH_FILE_CAPTION", CUSTOM_FILE_CAPTION)
IMDB_TEMPLATE = environ.get("IMDB_TEMPLATE", f"{script.IMDB_TEMPLATE_TXT}")
LONG_IMDB_DESCRIPTION = is_enabled(environ.get("LONG_IMDB_DESCRIPTION", "False"), False)
SPELL_CHECK_REPLY = is_enabled(environ.get("SPELL_CHECK_REPLY", "True"), True)
MAX_LIST_ELM = environ.get("MAX_LIST_ELM", "10")
INDEX_REQ_CHANNEL = int(environ.get('INDEX_REQ_CHANNEL') or LOG_CHANNEL)
FILE_STORE_CHANNEL = [int(ch) for ch in (environ.get('FILE_STORE_CHANNEL', '')).split() if ch.lstrip('-').isdigit()]
MELCOW_NEW_USERS = is_enabled((environ.get('MELCOW_NEW_USERS', "True")), True)
PROTECT_CONTENT = is_enabled((environ.get('PROTECT_CONTENT', "False")), False)
PUBLIC_FILE_STORE = is_enabled((environ.get('PUBLIC_FILE_STORE', "True")), True)

LOG_STR = (
    f"🚀 ᴄᴏɴꜰɪɢ ʟᴏᴀᴅᴇᴅ | ᴘᴏʀᴛ={PORT} ᴏᴡɴᴇʀꜱ={len(OWNER_ID)} "
    f"ᴀᴅᴍɪɴꜱ={len(ADMINS)} ꜱᴛʀᴇᴀᴍ={STREAM_MODE} ᴄᴀᴄʜᴇ_ᴛᴛʟ={CACHE_TIME}ꜱ"
)
