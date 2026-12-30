import logging
from pyrogram.errors import InputUserDeactivated, UserNotParticipant, FloodWait, UserIsBlocked, PeerIdInvalid, ChatAdminRequired
from info import *
from imdb import Cinemagoer
import asyncio
from pyrogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup
from pyrogram import enums
from typing import List, Optional, Set, Union
from Script import script
import pytz
import random
import re
import os
from datetime import datetime, timedelta, date, time
import string
from database.users_chats_db import db
from bs4 import BeautifulSoup
import aiohttp

from plugins.core_cache import (
    format_file_size,
    get_cached_imdb,
    get_http_session,
    is_miss,
    set_cached_imdb,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

BTN_URL_REGEX = re.compile(
    r"(\[([^\[]+?)\]\((buttonurl|buttonalert):(?:/{0,2})(.+?)(:same)?\))"
)

imdb = Cinemagoer()
TOKENS = {}
VERIFIED = {}
BANNED = {}
SMART_OPEN = '“'
SMART_CLOSE = '”'
START_CHAR = ('\'', '"', SMART_OPEN)

_PENDING_DELETE_TASKS: Set[asyncio.Task] = set()


async def _delete_after_delay(message, delay: float) -> None:
    if not message:
        return
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    handle = loop.call_later(delay, lambda: not fut.done() and fut.set_result(None))
    try:
        await fut
        await message.delete()
    except asyncio.CancelledError:
        handle.cancel()
    except Exception:
        pass


def schedule_delete(message, delay: float = 600.0) -> Optional[asyncio.Task]:
    """Schedule non-blocking message deletion via event-loop timer + task (no asyncio.sleep)."""
    if not message:
        return None
    try:
        task = asyncio.create_task(_delete_after_delay(message, float(delay)))
    except RuntimeError:
        return None
    _PENDING_DELETE_TASKS.add(task)
    task.add_done_callback(_PENDING_DELETE_TASKS.discard)
    return task


def cancel_pending_deletes() -> None:
    for task in list(_PENDING_DELETE_TASKS):
        if not task.done():
            task.cancel()
    _PENDING_DELETE_TASKS.clear()


# temp db for banned
class temp(object):
    BANNED_USERS = []
    BANNED_CHATS = []
    ME = None
    CURRENT = int(os.environ.get("SKIP", 2))
    CANCEL = False
    MELCOW = {}
    U_NAME = None
    B_NAME = None
    SETTINGS = {}
    VERIFY = {}
    SEND_ALL_TEMP = {}
    KEYWORD = {}


async def is_subscribed(bot, query=None, userid=None):
    invite_links = []
    target_uid = int(userid) if userid is not None else (query.from_user.id if query and query.from_user else None)
    if target_uid is None:
        return invite_links
    for ch_id in AUTH_CHANNEL:
        chat = None
        try:
            chat = await bot.get_chat(ch_id)
            user = await bot.get_chat_member(ch_id, target_uid)
        except UserNotParticipant:
            if chat and getattr(chat, "invite_link", None):
                invite_links.append(chat.invite_link)
        except Exception as e:
            logger.exception(e)
            continue
        else:
            if user.status != enums.ChatMemberStatus.BANNED:
                continue
    return invite_links



async def _fast_imdb_fetch(query: str, is_id: bool = False):
    """Fast API-key-free IMDb lookup via IMDb suggestion API + JSON-LD, with Cinemagoer fallback."""
    import json
    from urllib.parse import quote
    sess = await get_http_session()
    imdb_id = None
    title_hint = query
    year_hint = None
    poster_hint = None

    if is_id:
        imdb_id = str(query).lstrip("t")
    else:
        clean_q = re.sub(r"\s+", " ", query.strip())
        sug_url = f"https://v3.sg.media-imdb.com/suggestion/x/{quote(clean_q)}.json"
        try:
            async with sess.get(sug_url, timeout=aiohttp.ClientTimeout(total=4)) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    items = [d for d in (data.get("d") or []) if str(d.get("id", "")).startswith("tt")]
                    if items:
                        top = items[0]
                        imdb_id = top["id"].lstrip("t")
                        title_hint = top.get("l") or clean_q
                        year_hint = top.get("y")
                        poster_hint = (top.get("i") or {}).get("imageUrl")
        except Exception:
            pass

    if imdb_id:
        tt_id = f"tt{imdb_id}"
        page_url = f"https://www.imdb.com/title/{tt_id}/"
        try:
            headers = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"}
            async with sess.get(page_url, headers=headers, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status == 200:
                    html_txt = await resp.text()
                    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html_txt, re.DOTALL)
                    if m:
                        ld = json.loads(m.group(1))
                        genres = ld.get("genre") or []
                        if isinstance(genres, str):
                            genres = [genres]
                        agg = ld.get("aggregateRating") or {}
                        actors = [a.get("name") for a in (ld.get("actor") or []) if isinstance(a, dict) and a.get("name")]
                        directors = [d.get("name") for d in (ld.get("director") or []) if isinstance(d, dict) and d.get("name")]
                        pub_date = ld.get("datePublished") or year_hint or "N/A"
                        yr = str(pub_date)[:4] if pub_date and str(pub_date)[:4].isdigit() else year_hint
                        return {
                            "title": ld.get("name") or title_hint,
                            "votes": agg.get("ratingCount") or "N/A",
                            "aka": "N/A",
                            "seasons": "N/A",
                            "box_office": "N/A",
                            "localized_title": ld.get("alternateName") or ld.get("name") or title_hint,
                            "kind": ld.get("@type", "movie").lower(),
                            "imdb_id": tt_id,
                            "cast": ", ".join(actors[:10]) or "N/A",
                            "runtime": ld.get("duration", "N/A"),
                            "countries": "N/A",
                            "certificates": ld.get("contentRating") or "N/A",
                            "languages": "N/A",
                            "director": ", ".join(directors[:5]) or "N/A",
                            "writer": "N/A",
                            "producer": "N/A",
                            "composer": "N/A",
                            "cinematographer": "N/A",
                            "music_team": "N/A",
                            "distributors": "N/A",
                            "release_date": pub_date,
                            "year": yr or "N/A",
                            "genres": ", ".join(genres) or "N/A",
                            "poster": ld.get("image") or poster_hint,
                            "plot": (ld.get("description") or "")[:800],
                            "rating": str(agg.get("ratingValue") or "N/A"),
                            "url": page_url,
                        }
        except Exception:
            pass
    return None

async def get_poster(query, bulk=False, id=False, file=None):
    cache_key = f"imdb:{id}:{query}"
    if not bulk:
        cached = get_cached_imdb(cache_key)
        if not is_miss(cached):
            return cached
        fast_res = await _fast_imdb_fetch(str(query), is_id=bool(id))
        if fast_res:
            set_cached_imdb(cache_key, fast_res)
            return fast_res
    if not id:
        query_norm = (query.strip()).lower()
        title = query_norm
        year = re.findall(r'[1-2]\d{3}$', query_norm, re.IGNORECASE)
        if year:
            year = list_to_str(year[:1])
            title = (query_norm.replace(year, "")).strip()
        elif file is not None:
            year_match = re.findall(r'[1-2]\d{3}', file, re.IGNORECASE)
            year = list_to_str(year_match[:1]) if year_match else None
        else:
            year = None

        cache_key = f"imdb:{'bulk' if bulk else 'poster'}:{title}:{year or ''}:{LONG_IMDB_DESCRIPTION}"
        cached = get_cached_imdb(cache_key)
        if not is_miss(cached):
            return cached

        movieid = await asyncio.to_thread(imdb.search_movie, title.lower(), results=10)
        if not movieid:
            set_cached_imdb(cache_key, None)
            return None
        if year:
            filtered = list(filter(lambda k: str(k.get('year')) == str(year), movieid))
            if not filtered:
                filtered = movieid
        else:
            filtered = movieid
        movieid = list(filter(lambda k: k.get('kind') in ['movie', 'tv series'], filtered))
        if not movieid:
            movieid = filtered
        if bulk:
            set_cached_imdb(cache_key, movieid)
            return movieid
        resolved_movie_id = movieid[0].movieID
    else:
        resolved_movie_id = query
        cache_key = f"imdb:id:{resolved_movie_id}:{LONG_IMDB_DESCRIPTION}"
        cached = get_cached_imdb(cache_key)
        if not is_miss(cached):
            return cached

    id_cache_key = f"imdb:id:{resolved_movie_id}:{LONG_IMDB_DESCRIPTION}"
    cached_by_id = get_cached_imdb(id_cache_key)
    if not is_miss(cached_by_id):
        if not id:
            set_cached_imdb(cache_key, cached_by_id)
        return cached_by_id

    movie = await asyncio.to_thread(imdb.get_movie, resolved_movie_id)
    if not movie:
        return None
    if movie.get("original air date"):
        release_date = movie["original air date"]
    elif movie.get("year"):
        release_date = movie.get("year")
    else:
        release_date = "N/A"
    plot = ""
    if not LONG_IMDB_DESCRIPTION:
        plot = movie.get('plot')
        if plot and len(plot) > 0:
            plot = plot[0]
    else:
        plot = movie.get('plot outline')
    if plot and len(plot) > 800:
        plot = plot[0:800] + "..."

    poster_data = {
        'title': movie.get('title'),
        'votes': movie.get('votes'),
        "aka": list_to_str(movie.get("akas")),
        "seasons": movie.get("number of seasons"),
        "box_office": movie.get('box office'),
        'localized_title': movie.get('localized title'),
        'kind': movie.get("kind"),
        "imdb_id": f"tt{movie.get('imdbID')}",
        "cast": list_to_str(movie.get("cast")),
        "runtime": list_to_str(movie.get("runtimes")),
        "countries": list_to_str(movie.get("countries")),
        "certificates": list_to_str(movie.get("certificates")),
        "languages": list_to_str(movie.get("languages")),
        "director": list_to_str(movie.get("director")),
        "writer": list_to_str(movie.get("writer")),
        "producer": list_to_str(movie.get("producer")),
        "composer": list_to_str(movie.get("composer")),
        "cinematographer": list_to_str(movie.get("cinematographer")),
        "music_team": list_to_str(movie.get("music department")),
        "distributors": list_to_str(movie.get("distributors")),
        'release_date': release_date,
        'year': movie.get('year'),
        'genres': list_to_str(movie.get("genres")),
        'poster': movie.get('full-size cover url'),
        'plot': plot,
        'rating': str(movie.get("rating")),
        'url': f'https://www.imdb.com/title/tt{resolved_movie_id}'
    }
    set_cached_imdb(id_cache_key, poster_data)
    if not id:
        set_cached_imdb(cache_key, poster_data)
    return poster_data


async def broadcast_messages(user_id, message):
    try:
        await message.copy(chat_id=user_id)
        return True, "Success"
    except FloodWait as e:
        wait_s = get_floodwait_seconds(e)
        if wait_s <= 20:
            await asyncio.sleep(wait_s + 0.25)
            try:
                await message.copy(chat_id=user_id)
                return True, "Success"
            except Exception:
                return False, "Error"
        open_breaker(user_id, wait_s, "broadcast")
        return False, "FloodWait"
    except InputUserDeactivated:
        await db.delete_user(int(user_id))
        logger.info(f"🧹 ʀᴇᴍᴏᴠᴇᴅ ᴅᴇᴀᴄᴛɪᴠᴀᴛᴇᴅ ᴜꜱᴇʀ | uid={user_id}")
        return False, "Deleted"
    except UserIsBlocked:
        logger.info(f"⚠️ ᴜꜱᴇʀ ʙʟᴏᴄᴋᴇᴅ ʙᴏᴛ | uid={user_id}")
        return False, "Blocked"
    except PeerIdInvalid:
        await db.delete_user(int(user_id))
        logger.info(f"🧹 ʀᴇᴍᴏᴠᴇᴅ ɪɴᴠᴀʟɪᴅ ᴘᴇᴇʀ | uid={user_id}")
        return False, "Error"
    except Exception:
        return False, "Error"


async def search_gagala(text):
    usr_agent = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/61.0.3163.100 Safari/537.36'
    }
    text = text.replace(" ", '+')
    url = f'https://www.google.com/search?q={text}'
    session = await get_http_session()
    timeout = aiohttp.ClientTimeout(total=10, connect=5, sock_read=8)
    async with session.get(url, headers=usr_agent, timeout=timeout) as response:
        response.raise_for_status()
        html_text = await response.text()
    soup = BeautifulSoup(html_text, 'html.parser')
    titles = soup.find_all('h3')
    return [title.getText() for title in titles]


async def get_settings(group_id):
    return await db.get_settings(group_id)


async def save_group_settings(group_id, key, value):
    current = dict(await get_settings(group_id))
    current[key] = value
    await db.update_settings(group_id, current)


def get_size(size):
    """Get size in readable format"""
    return format_file_size(size or 0)

def split_list(l, n):
    for i in range(0, len(l), n):
        yield l[i:i + n]  

def get_file_id(msg: Message):
    if msg.media:
        for message_type in (
            "photo",
            "animation",
            "audio",
            "document",
            "video",
            "video_note",
            "voice",
            "sticker"
        ):
            obj = getattr(msg, message_type)
            if obj:
                setattr(obj, "message_type", message_type)
                return obj

def extract_user(message: Message) -> Union[int, str]:
    """extracts the user from a message"""
    # https://github.com/SpEcHiDe/PyroGramBot/blob/f30e2cca12002121bad1982f68cd0ff9814ce027/pyrobot/helper_functions/extract_user.py#L7
    user_id = None
    user_first_name = None
    if message.reply_to_message:
        user_id = message.reply_to_message.from_user.id
        user_first_name = message.reply_to_message.from_user.first_name

    elif len(message.command) > 1:
        if (
            len(message.entities) > 1 and
            message.entities[1].type == enums.MessageEntityType.TEXT_MENTION
        ):
           
            required_entity = message.entities[1]
            user_id = required_entity.user.id
            user_first_name = required_entity.user.first_name
        else:
            user_id = message.command[1]
            # don't want to make a request -_-
            user_first_name = user_id
        try:
            user_id = int(user_id)
        except ValueError:
            pass
    else:
        user_id = message.from_user.id
        user_first_name = message.from_user.first_name
    return (user_id, user_first_name)

def list_to_str(k):
    if not k:
        return "N/A"
    elif len(k) == 1:
        return str(k[0])
    elif MAX_LIST_ELM:
        k = k[:int(MAX_LIST_ELM)]
        return ' '.join(f'{elem}, ' for elem in k)
    else:
        return ' '.join(f'{elem}, ' for elem in k)

def last_online(from_user):
    time = ""
    if from_user.is_bot:
        time += "🤖 Bot :("
    elif from_user.status == enums.UserStatus.RECENTLY:
        time += "Recently"
    elif from_user.status == enums.UserStatus.LAST_WEEK:
        time += "Within the last week"
    elif from_user.status == enums.UserStatus.LAST_MONTH:
        time += "Within the last month"
    elif from_user.status == enums.UserStatus.LONG_AGO:
        time += "A long time ago :("
    elif from_user.status == enums.UserStatus.ONLINE:
        time += "Currently Online"
    elif from_user.status == enums.UserStatus.OFFLINE:
        time += from_user.last_online_date.strftime("%a, %d %b %Y, %H:%M:%S")
    return time


def split_quotes(text: str) -> List:
    if not any(text.startswith(char) for char in START_CHAR):
        return text.split(None, 1)
    counter = 1  # ignore first char -> is some kind of quote
    while counter < len(text):
        if text[counter] == "\\":
            counter += 1
        elif text[counter] == text[0] or (text[0] == SMART_OPEN and text[counter] == SMART_CLOSE):
            break
        counter += 1
    else:
        return text.split(None, 1)

    # 1 to avoid starting quote, and counter is exclusive so avoids ending
    key = remove_escapes(text[1:counter].strip())
    # index will be in range, or `else` would have been executed and returned
    rest = text[counter + 1:].strip()
    if not key:
        key = text[0] + text[0]
    return list(filter(None, [key, rest]))

def gfilterparser(text, keyword):
    if "buttonalert" in text:
        text = (text.replace("\n", "\\n").replace("\t", "\\t"))
    buttons = []
    note_data = ""
    prev = 0
    i = 0
    alerts = []
    for match in BTN_URL_REGEX.finditer(text):
        # Check if btnurl is escaped
        n_escapes = 0
        to_check = match.start(1) - 1
        while to_check > 0 and text[to_check] == "\\":
            n_escapes += 1
            to_check -= 1

        # if even, not escaped -> create button
        if n_escapes % 2 == 0:
            note_data += text[prev:match.start(1)]
            prev = match.end(1)
            if match.group(3) == "buttonalert":
                # create a thruple with button label, url, and newline status
                if bool(match.group(5)) and buttons:
                    buttons[-1].append(InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"gfilteralert:{i}:{keyword}"
                    ))
                else:
                    buttons.append([InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"gfilteralert:{i}:{keyword}"
                    )])
                i += 1
                alerts.append(match.group(4))
            elif bool(match.group(5)) and buttons:
                buttons[-1].append(InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                ))
            else:
                buttons.append([InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                )])

        else:
            note_data += text[prev:to_check]
            prev = match.start(1) - 1
    else:
        note_data += text[prev:]

    try:
        return note_data, buttons, alerts
    except:
        return note_data, buttons, None

def parser(text, keyword):
    if "buttonalert" in text:
        text = (text.replace("\n", "\\n").replace("\t", "\\t"))
    buttons = []
    note_data = ""
    prev = 0
    i = 0
    alerts = []
    for match in BTN_URL_REGEX.finditer(text):
        # Check if btnurl is escaped
        n_escapes = 0
        to_check = match.start(1) - 1
        while to_check > 0 and text[to_check] == "\\":
            n_escapes += 1
            to_check -= 1

        # if even, not escaped -> create button
        if n_escapes % 2 == 0:
            note_data += text[prev:match.start(1)]
            prev = match.end(1)
            if match.group(3) == "buttonalert":
                # create a thruple with button label, url, and newline status
                if bool(match.group(5)) and buttons:
                    buttons[-1].append(InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"alertmessage:{i}:{keyword}"
                    ))
                else:
                    buttons.append([InlineKeyboardButton(
                        text=match.group(2),
                        callback_data=f"alertmessage:{i}:{keyword}"
                    )])
                i += 1
                alerts.append(match.group(4))
            elif bool(match.group(5)) and buttons:
                buttons[-1].append(InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                ))
            else:
                buttons.append([InlineKeyboardButton(
                    text=match.group(2),
                    url=match.group(4).replace(" ", "")
                )])

        else:
            note_data += text[prev:to_check]
            prev = match.start(1) - 1
    else:
        note_data += text[prev:]

    try:
        return note_data, buttons, alerts
    except:
        return note_data, buttons, None

def remove_escapes(text: str) -> str:
    res = ""
    is_escaped = False
    for counter in range(len(text)):
        if is_escaped:
            res += text[counter]
            is_escaped = False
        elif text[counter] == "\\":
            is_escaped = True
        else:
            res += text[counter]
    return res


def humanbytes(size):
    if not size:
        return ""
    power = 2**10
    n = 0
    Dic_powerN = {0: ' ', 1: 'Ki', 2: 'Mi', 3: 'Gi', 4: 'Ti'}
    while size > power:
        size /= power
        n += 1
    return str(round(size, 2)) + " " + Dic_powerN[n] + 'B'

async def get_shortlink(chat_id, link):
    settings = await get_settings(chat_id) #fetching settings for group
    if 'shortlink' in settings.keys():
        URL = settings['shortlink']
    else:
        URL = SHORTLINK_URL
    if 'shortlink_api' in settings.keys():
        API = settings['shortlink_api']
    else:
        API = SHORTLINK_API
    https = link.split(":")[0] #splitting https or http from link
    if "http" == https: #if https == "http":
        https = "https"
        link = link.replace("http", https) #replacing http to https
    if URL == "api.shareus.in":
        url = f'https://{URL}/shortLink'
        params = {
            "token": API,
            "format": "json",
            "link": link,
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, raise_for_status=True, ssl=False) as response:
                    data = await response.json(content_type="text/html")
                    if data["status"] == "success":
                        return data["shortlink"]
                    else:
                        logger.error(f"Error: {data['message']}")
                        return f'https://{URL}/shortLink?token={API}&format=json&link={link}'
        except Exception as e:
            logger.error(e)
            return f'https://{URL}/shortLink?token={API}&format=json&link={link}'
    else:
        url = f'https://{URL}/api'
        params = {
            "api": API,
            "url": link,
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, raise_for_status=True, ssl=False) as response:
                    data = await response.json()
                    if data["status"] == "success":
                        return data["shortenedUrl"]
                    else:
                        logger.error(f"Error: {data['message']}")
                        if URL == 'clicksfly.com':
                            return f'https://{URL}/api?api={API}&url={link}'
                        else:
                            return f'https://{URL}/api?api={API}&link={link}'
        except Exception as e:
            logger.error(e)
            if URL == 'clicksfly.com':
                return f'https://{URL}/api?api={API}&url={link}'
            else:
                return f'https://{URL}/api?api={API}&link={link}'

async def get_verify_shorted_link(num, link):
    if int(num) == 1:
        API = SHORTLINK_API
        URL = SHORTLINK_URL
    else:
        API = VERIFY2_API
        URL = VERIFY2_URL
    https = link.split(":")[0]
    if "http" == https:
        https = "https"
        link = link.replace("http", https)

    if URL == "api.shareus.in":
        url = f"https://{URL}/shortLink"
        params = {"token": API,
                  "format": "json",
                  "link": link,
                  }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, raise_for_status=True, ssl=False) as response:
                    data = await response.json(content_type="text/html")
                    if data["status"] == "success":
                        return data["shortlink"]
                    else:
                        logger.error(f"Error: {data['message']}")
                        return f'https://{URL}/shortLink?token={API}&format=json&link={link}'

        except Exception as e:
            logger.error(e)
            return f'https://{URL}/shortLink?token={API}&format=json&link={link}'
    else:
        url = f'https://{URL}/api'
        params = {'api': API,
                  'url': link,
                  }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, params=params, raise_for_status=True, ssl=False) as response:
                    data = await response.json()
                    if data["status"] == "success":
                        return data["shortenedUrl"]
                    else:
                        logger.error(f"Error: {data['message']}")
                        if URL == 'clicksfly.com':
                            return f'https://{URL}/api?api={API}&url={link}'
                        else:
                            return f'https://{URL}/api?api={API}&link={link}'
        except Exception as e:
            logger.error(e)
            if URL == 'clicksfly.com':
                return f'https://{URL}/api?api={API}&url={link}'
            else:
                return f'https://{URL}/api?api={API}&link={link}'

async def check_token(bot, userid, token):
    user = await bot.get_users(userid)
    if not await db.is_user_exist(user.id):
        await db.add_user(user.id, user.first_name)
        await bot.send_message(LOG_CHANNEL, script.LOG_TEXT_P.format(user.id, user.mention))
    if user.id in TOKENS.keys():
        TKN = TOKENS[user.id]
        if token in TKN.keys():
            is_used = TKN[token]
            if is_used == True:
                return False
            else:
                return True
    else:
        return False

async def get_token(bot, userid, link, fileid):
    user = await bot.get_users(userid)
    if not await db.is_user_exist(user.id):
        await db.add_user(user.id, user.first_name)
        await bot.send_message(LOG_CHANNEL, script.LOG_TEXT_P.format(user.id, user.mention))
    token = ''.join(random.choices(string.ascii_letters + string.digits, k=7))
    TOKENS[user.id] = {token: False}
    url = f"{link}verify-{user.id}-{token}-{fileid}"
    status = await get_verify_status(user.id)
    date_var = status["date"]
    time_var = status["time"]
    hour, minute, second = time_var.split(":")
    year, month, day = date_var.split("-")
    last_date, last_time = str((datetime(year=int(year), month=int(month), day=int(day), hour=int(hour), minute=int(minute), second=int(second)))-timedelta(hours=12)).split(" ")
    tz = pytz.timezone('Asia/Kolkata')
    curr_date, curr_time = str(datetime.now(tz)).split(" ")
    if last_date == curr_date:
        vr_num = 2
    else:
        vr_num = 1
    shortened_verify_url = await get_verify_shorted_link(vr_num, url)
    return str(shortened_verify_url)

async def send_all(bot, userid, files, ident):
    invite_links = await is_subscribed(bot=bot, userid=userid)
    btn = []
    if AUTH_CHANNEL and len(invite_links) >= 1:
        #this is written by tg: @programcrasher
        for chnl_num, link in enumerate(invite_links, start=1):
            if chnl_num == 1:
                channel_num = "1sᴛ"
            elif chnl_num == 2:
                channel_num = "2ɴᴅ"
            elif chnl_num == 3:
                channel_num = "3ʀᴅ"
            else:
                channel_num = str(chnl_num)+"ᴛʜ"
            btn.append([
                InlineKeyboardButton(f"❆ Jᴏɪɴ {channel_num} Cʜᴀɴɴᴇʟ ❆", url=link)
            ])
        if ident == 'filep' or 'checksubp':
            pre = 'checksubp'
        else:
            pre = 'checksub' 
        btn.append([
            InlineKeyboardButton("↻ Tʀʏ Aɢᴀɪɴ", callback_data=f"{pre}#send_all")
        ])
        await bot.send_message(
            chat_id=userid,
            text="**Yᴏᴜ ᴀʀᴇ ɴᴏᴛ ɪɴ ᴏᴜʀ Bᴀᴄᴋ-ᴜᴘ ᴄʜᴀɴɴᴇʟs ɢɪᴠᴇɴ ʙᴇʟᴏᴡ sᴏ ʏᴏᴜ ᴅᴏɴ'ᴛ ɢᴇᴛ ᴛʜᴇ ᴍᴏᴠɪᴇ ғɪʟᴇ...\n\nIғ ʏᴏᴜ ᴡᴀɴᴛ ᴛʜᴇ ᴍᴏᴠɪᴇ ғɪʟᴇ, ᴄʟɪᴄᴋ ᴏɴ ᴛʜᴇ ɢɪᴠᴇɴ ʙᴜᴛᴛᴏɴs ʙᴇʟᴏᴡ ᴀɴᴅ ᴊᴏɪɴ ᴏᴜʀ ʙᴀᴄᴋ-ᴜᴘ ᴄʜᴀɴɴᴇʟs, ᴛʜᴇɴ ᴄʟɪᴄᴋ ᴏɴ ᴛʜᴇ '↻ Tʀʏ Aɢᴀɪɴ' ʙᴜᴛᴛᴏɴ ʙᴇʟᴏᴡ...\n\nTʜᴇɴ ʏᴏᴜ ᴡɪʟʟ ɢᴇᴛ ᴛʜᴇ ᴍᴏᴠɪᴇ ғɪʟᴇs...**",
            reply_markup=InlineKeyboardMarkup(btn),
            parse_mode=enums.ParseMode.MARKDOWN
        )
        return 'fsub'
    
    if IS_VERIFY and not await check_verification(bot, userid):
        btn = [[
            InlineKeyboardButton("Vᴇʀɪғʏ", url=await get_token(bot, userid, f"https://telegram.me/{temp.U_NAME}?start=", 'send_all')),
            InlineKeyboardButton("Hᴏᴡ Tᴏ Vᴇʀɪғʏ", url=HOW_TO_VERIFY)
        ]]
        await bot.send_message(
            chat_id=userid,
            text="<b>Yᴏᴜ ᴀʀᴇ ɴᴏᴛ ᴠᴇʀɪғɪᴇᴅ!\nKɪɴᴅʟʏ ᴠᴇʀɪғʏ ᴛᴏ ᴄᴏɴᴛɪɴᴜᴇ Sᴏ ᴛʜᴀᴛ ʏᴏᴜ ᴄᴀɴ ɢᴇᴛ ᴀᴄᴄᴇss ᴛᴏ ᴜɴʟɪᴍɪᴛᴇᴅ ᴍᴏᴠɪᴇs ᴜɴᴛɪʟ 12 ʜᴏᴜʀs ғʀᴏᴍ ɴᴏᴡ !</b>",
            protect_content=True if PROTECT_CONTENT else False,
            reply_markup=InlineKeyboardMarkup(btn)
        )
        return 'verify'
    
    for file in files:
        f_caption = file.caption
        title = file.file_name
        size = get_size(file.file_size)
        if CUSTOM_FILE_CAPTION:
            try:
                f_caption = CUSTOM_FILE_CAPTION.format(file_name='' if title is None else title,
                                                        file_size='' if size is None else size,
                                                        file_caption='' if f_caption is None else f_caption)
            except Exception as e:
                logger.warning(f"⚠️ ᴄᴀᴘᴛɪᴏɴ ꜰᴏʀᴍᴀᴛ ᴇʀʀᴏʀ | err={type(e).__name__}")
                f_caption = f_caption
        if f_caption is None:
            f_caption = f"{title}"
        try:
            await bot.send_cached_media(
                chat_id=userid,
                file_id=file.file_id,
                caption=f_caption,
                protect_content=True if ident == "filep" else False,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                        InlineKeyboardButton('Sᴜᴘᴘᴏʀᴛ Gʀᴏᴜᴘ', url=GRP_LNK),
                        InlineKeyboardButton('Uᴘᴅᴀᴛᴇs Cʜᴀɴɴᴇʟ', url=CHNL_LNK)
                    ]
                    ]
                )
            )
        except UserIsBlocked:
            logger.error(f"Usᴇʀ: {userid} ʙʟᴏᴄᴋᴇᴅ ᴛʜᴇ ʙᴏᴛ. Uɴʙʟᴏᴄᴋ ᴛʜᴇ ʙᴏᴛ!")
            return "Usᴇʀ ɪs ʙʟᴏᴄᴋᴇᴅ ᴛʜᴇ ʙᴏᴛ ! Uɴʙʟᴏᴄᴋ ᴛᴏ sᴇɴᴅ ғɪʟᴇs!"
        except PeerIdInvalid:
            logger.error("Eʀʀᴏʀ: Pᴇᴇʀ ID ɪɴᴠᴀʟɪᴅ !")
            return "Pᴇᴇʀ ID ɪɴᴠᴀʟɪᴅ !"
        except Exception as e:
            logger.error(f"Eʀʀᴏʀ: {e}")
            return f"Eʀʀᴏʀ: {e}"
    return 'done'

async def get_verify_status(userid):
    status = temp.VERIFY.get(userid)
    if not status:
        status = await db.get_verified(userid)
        temp.VERIFY[userid] = status
    return status
    
async def update_verify_status(userid, date_temp, time_temp):
    status = await get_verify_status(userid)
    status["date"] = date_temp
    status["time"] = time_temp
    temp.VERIFY[userid] = status
    await db.update_verification(userid, date_temp, time_temp)

async def verify_user(bot, userid, token):
    user = await bot.get_users(int(userid))
    if not await db.is_user_exist(user.id):
        await db.add_user(user.id, user.first_name)
        await bot.send_message(LOG_CHANNEL, script.LOG_TEXT_P.format(user.id, user.mention))
    TOKENS[user.id] = {token: True}
    tz = pytz.timezone('Asia/Kolkata')
    date_var = datetime.now(tz)+timedelta(hours=12)
    temp_time = date_var.strftime("%H:%M:%S")
    date_var, time_var = str(date_var).split(" ")
    await update_verify_status(user.id, date_var, temp_time)

async def check_verification(bot, userid):
    user = await bot.get_users(int(userid))
    if not await db.is_user_exist(user.id):
        await db.add_user(user.id, user.first_name)
        await bot.send_message(LOG_CHANNEL, script.LOG_TEXT_P.format(user.id, user.mention))
    tz = pytz.timezone('Asia/Kolkata')
    today = date.today()
    now = datetime.now(tz)
    curr_time = now.strftime("%H:%M:%S")
    hour1, minute1, second1 = curr_time.split(":")
    curr_time = time(int(hour1), int(minute1), int(second1))
    status = await get_verify_status(user.id)
    date_var = status["date"]
    time_var = status["time"]
    years, month, day = date_var.split('-')
    comp_date = date(int(years), int(month), int(day))
    hour, minute, second = time_var.split(":")
    comp_time = time(int(hour), int(minute), int(second))
    if comp_date<today:
        return False
    else:
        if comp_date == today:
            if comp_time<curr_time:
                return False
            else:
                return True
        else:
            return True


from plugins.core_cache import (
    close_http_session,
    get_cached_admin_settings,
    is_miss as _cache_is_miss,
    set_cached_admin_settings,
)
from plugins.flood_shield import (
    open_breaker,
    safe_send_cached_media,
    safe_send_message,
)


def get_floodwait_seconds(exc) -> int:
    return int(getattr(exc, "value", getattr(exc, "x", 0)) or 0)


async def get_admin_settings(force_refresh: bool = False):
    if not force_refresh:
        cached = get_cached_admin_settings("global")
        if not _cache_is_miss(cached):
            return dict(cached)
    cfg = await db.get_admin_settings(force_refresh=force_refresh)
    set_cached_admin_settings(cfg, "global")
    return dict(cfg)


async def safe_log_message(bot, text: str) -> None:
    if not LOG_CHANNEL:
        return
    await safe_send_message(bot, LOG_CHANNEL, text)


async def get_file_delivery_markup(file_id: str):
    cfg = await get_admin_settings()
    base = (cfg.get("base_url") or BASE_URL or "").strip().rstrip("/")
    rows = []
    if base and cfg.get("stream_watch", True):
        rows.append([
            InlineKeyboardButton("🎬 ᴡᴀᴛᴄʜ", url=f"{base}/watch/{file_id}"),
            InlineKeyboardButton("📦 ᴅᴏᴡɴʟᴏᴀᴅ", url=f"{base}/dl/{file_id}"),
        ])
    rows.append([InlineKeyboardButton("📢 ᴜᴘᴅᴀᴛᴇꜱ ᴄʜᴀɴɴᴇʟ", url=CHNL_LNK)])
    return InlineKeyboardMarkup(rows)
