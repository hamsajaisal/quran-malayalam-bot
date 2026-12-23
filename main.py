import os
import json
import logging
import uuid
import sqlite3
import re
import asyncio
import html
from collections import OrderedDict
from telegram import (
    Update,
    InlineQueryResultArticle,
    InputTextMessageContent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    InlineQueryHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)
from telegram.error import BadRequest, Forbidden
from telegram.helpers import escape_markdown

from tafsir import page_label, has_tafsir, is_available as tafsir_available, get_words, get_section, interpretation_pages, word_meaning_pages
import search

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO, and Telegram API URLs contain the bot token
logging.getLogger("httpx").setLevel(logging.WARNING)

# Load Malayalam data
with open("quran.json", "r", encoding="utf-8") as f:
    QURAN_DATA = json.load(f)

MALAYALAM = {}
SURAH_NAMES = {}
for surah in QURAN_DATA["surahs"]:
    num = surah["number"]
    SURAH_NAMES[num] = surah["name"]
    MALAYALAM[num] = {}
    for verse in surah["verses"]:
        MALAYALAM[num][verse["number"]] = verse["text"]

# Load Arabic data
with open("arabic.json", "r", encoding="utf-8") as f:
    raw_arabic = json.load(f)

ARABIC = {}
for surah_key, verses in raw_arabic.items():
    ARABIC[int(surah_key)] = {int(v): t for v, t in verses.items()}

DB_PATH = os.environ.get("DATABASE_PATH")
if not DB_PATH:
    if os.path.exists("/data") and os.path.isdir("/data"):
        DB_PATH = "/data/bot_data.db"
    else:
        DB_PATH = "bot_data.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            first_name TEXT,
            username TEXT,
            preference TEXT DEFAULT 'both',
            joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Migration: add qari column if it doesn't exist
    try:
        cursor.execute("ALTER TABLE users ADD COLUMN qari TEXT DEFAULT 'Alafasy_128kbps'")
    except sqlite3.OperationalError:
        pass
    # Migration: add tafsir (show interpretation button) column, ON by default
    try:
        cursor.execute("ALTER TABLE users ADD COLUMN tafsir INTEGER DEFAULT 1")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.close()

# Run database initialization
init_db()

def register_user(user_id: int, first_name: str, username: str):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO users (user_id, first_name, username)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                first_name = excluded.first_name,
                username = excluded.username
        """, (user_id, first_name, username))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Error registering user: {e}")

def get_pref(user_id: int) -> str:
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT preference FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        conn.close()
        if row:
            return row[0]
    except Exception as e:
        logger.error(f"Error getting preference: {e}")
    return "both"

def set_pref(user_id: int, pref: str):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO users (user_id, preference)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET preference = excluded.preference
        """, (user_id, pref))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Error setting preference: {e}")

def get_qari(user_id: int) -> str:
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT qari FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        conn.close()
        if row and row[0]:
            return row[0]
    except Exception as e:
        logger.error(f"Error getting qari: {e}")
    return "Alafasy_128kbps"

def set_qari(user_id: int, qari: str):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO users (user_id, qari)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET qari = excluded.qari
        """, (user_id, qari))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Error setting qari: {e}")

def get_tafsir_pref(user_id: int) -> bool:
    """Whether the user wants the interpretation (വ്യാഖ്യാനം) button. ON by default."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT tafsir FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        conn.close()
        if row and row[0] is not None:
            return bool(row[0])
    except Exception as e:
        logger.error(f"Error getting tafsir preference: {e}")
    return True

def set_tafsir_pref(user_id: int, enabled: bool):
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO users (user_id, tafsir)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET tafsir = excluded.tafsir
        """, (user_id, 1 if enabled else 0))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Error setting tafsir preference: {e}")

def get_all_users() -> list[int]:
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT user_id FROM users")
        rows = cursor.fetchall()
        conn.close()
        return [row[0] for row in rows]
    except Exception as e:
        logger.error(f"Error getting all users: {e}")
        return []

def register_interaction(update: Update):
    user = update.effective_user
    if user:
        register_user(user.id, user.first_name, user.username)

# Load Admin IDs from env
ADMIN_IDS = [
    int(x.strip())
    for x in os.environ.get("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
]

# Track Qira'at interactive state
USER_STATE = {}


def parse_query(text: str):
    # Normalize input text
    text = text.strip()
    text = re.sub(r'\s*:\s*', ':', text)
    text = re.sub(r'\s*-\s*', '-', text)
    text = re.sub(r'\s*_\s*', '_', text)
    text = re.sub(r'\s*,\s*', ',', text)
    text = re.sub(r'\s+', ' ', text)

    # Find the first separator among ':', ' ', '_', '-'
    separators = [':', ' ', '_', '-']
    first_sep = None
    first_index = len(text)
    
    for sep in separators:
        idx = text.find(sep)
        if idx != -1 and idx < first_index:
            first_index = idx
            first_sep = sep

    if first_sep is None:
        return None, None

    chapter_str = text[:first_index]
    verse_spec = text[first_index + 1:]

    try:
        surah_num = int(chapter_str)
    except ValueError:
        return None, None

    if surah_num < 1 or surah_num > 114:
        return None, None

    verse_parts = verse_spec.split(",")
    verses = []
    
    for part in verse_parts:
        if not part:
            continue
        if "-" in part:
            subparts = part.split("-")
            if len(subparts) != 2:
                return None, None
            try:
                start = int(subparts[0])
                end = int(subparts[1])
                if start <= 0 or end <= 0:
                    return None, None
                if start > end:
                    start, end = end, start
                verses.extend(range(start, end + 1))
            except ValueError:
                return None, None
        else:
            try:
                val = int(part)
                if val <= 0:
                    return None, None
                verses.append(val)
            except ValueError:
                return None, None

    if not verses:
        return None, None

    # Limit verses to a maximum of 30 to avoid message size limits
    MAX_VERSES_LIMIT = 30
    if len(verses) > MAX_VERSES_LIMIT:
        verses = verses[:MAX_VERSES_LIMIT]

    return surah_num, verses


def format_verses(surah_num: int, verse_nums: list[int], pref: str) -> list[tuple[str, list[int]]]:
    surah_name = SURAH_NAMES.get(surah_num)
    if not surah_name:
        return [("സൂറ കണ്ടെത്തിയില്ല. Surah not found.", [])]

    messages = []
    current_message = f"*സൂറത്ത്: {surah_num}. {surah_name}*\n\n"
    current_verses = []
    
    for verse_num in verse_nums:
        ml_text = MALAYALAM.get(surah_num, {}).get(verse_num)
        ar_text = ARABIC.get(surah_num, {}).get(verse_num)

        if not ml_text and not ar_text:
            verse_str = f"*വചനം: {verse_num}*\nആയത്ത് കണ്ടെത്തിയില്ല. Verse not found.\n\n"
        else:
            verse_str = f"*വചനം: {verse_num}*\n"
            if pref == "arabic" and ar_text:
                verse_str += ar_text + "\n\n"
            elif pref == "malayalam" and ml_text:
                verse_str += ml_text + "\n\n"
            else:
                # both
                parts = []
                if ar_text:
                    parts.append(ar_text)
                if ml_text:
                    parts.append(ml_text)
                verse_str += "\n\n".join(parts) + "\n\n"
        
        # Split message if it exceeds 4000 characters
        if len(current_message) + len(verse_str) > 4000:
            messages.append((current_message.strip(), current_verses))
            current_message = f"*സൂറത്ത്: {surah_num}. {surah_name} (തുടർച്ച...)*\n\n" + verse_str
            current_verses = [verse_num]
        else:
            current_message += verse_str
            current_verses.append(verse_num)
            
    messages.append((current_message.strip(), current_verses))
    return messages


def get_qiraat_page(surah_num: int, start_verse: int, pref: str) -> tuple[str, InlineKeyboardMarkup]:
    surah_name = SURAH_NAMES.get(surah_num, f"Surah {surah_num}")
    total_verses = len(MALAYALAM.get(surah_num, {}))
    if total_verses == 0:
        total_verses = len(ARABIC.get(surah_num, {}))
        
    end_verse = min(start_verse + 4, total_verses)
    verse_nums = list(range(start_verse, end_verse + 1))
    
    header = f"*📖 ഖിറാഅത്ത് മോഡ് (Qira'at Mode)*\n*സൂറത്ത്: {surah_num}. {surah_name}* (ആയത്തുകൾ: {start_verse} - {end_verse} / {total_verses})\n\n"
    
    parts = []
    for v in verse_nums:
        ml_text = MALAYALAM.get(surah_num, {}).get(v)
        ar_text = ARABIC.get(surah_num, {}).get(v)
        
        verse_str = f"*ആയത്ത്: {v}*\n"
        if pref == "arabic" and ar_text:
            verse_str += ar_text
        elif pref == "malayalam" and ml_text:
            verse_str += ml_text
        else:
            v_parts = []
            if ar_text:
                v_parts.append(ar_text)
            if ml_text:
                v_parts.append(ml_text)
            verse_str += "\n\n".join(v_parts)
        parts.append(verse_str)
        
    body = "\n\n---\n\n".join(parts)
    text = header + body
    
    if len(text) > 4000:
        text = text[:3900] + "\n\n...(Truncated due to length)"
        
    # Audio buttons row: 🔊 1 | 🔊 2 | ...
    audio_buttons = []
    for v in verse_nums:
        audio_buttons.append(InlineKeyboardButton(f"🔊 {v}", callback_data=f"qiraat_play_{surah_num}_{v}"))

    # Navigation buttons
    nav_buttons = []
    if start_verse > 1:
        prev_start = max(1, start_verse - 5)
        nav_buttons.append(InlineKeyboardButton("⬅️ മുൻപത്തെ (Prev)", callback_data=f"qiraat_page_{surah_num}_{prev_start}"))
    if end_verse < total_verses:
        next_start = end_verse + 1
        nav_buttons.append(InlineKeyboardButton("അടുത്തത് (Next) ➡️", callback_data=f"qiraat_page_{surah_num}_{next_start}"))
        
    keyboard = []
    if audio_buttons:
        keyboard.append(audio_buttons)
    if nav_buttons:
        keyboard.append(nav_buttons)

    return text, InlineKeyboardMarkup(keyboard)


def tafsir_buttons(surah_num: int, verse_nums: list[int], show_interp: bool = True) -> list:
    """Keyboard rows with word-meaning (വാക്കർത്ഥം) and interpretation (വ്യാഖ്യാനം) buttons."""
    if not has_tafsir(surah_num):
        return []
    verse_nums = [v for v in verse_nums if MALAYALAM.get(surah_num, {}).get(v) or ARABIC.get(surah_num, {}).get(v)]
    if not verse_nums:
        return []
    rows = []
    if len(verse_nums) == 1:
        v = verse_nums[0]
        row = []
        if get_words(surah_num, v):
            row.append(InlineKeyboardButton("📖 വാക്കർത്ഥം", callback_data=f"tfw_{surah_num}_{v}"))
        if show_interp and get_section(surah_num, v):
            row.append(InlineKeyboardButton("📚 വ്യാഖ്യാനം", callback_data=f"tfi_{surah_num}_{v}"))
        if row:
            rows.append(row)
        return rows
    # several verses: one word-meaning button per verse, one interpretation button per section
    word_buttons = [
        InlineKeyboardButton(f"📖 {v}", callback_data=f"tfw_{surah_num}_{v}")
        for v in verse_nums if get_words(surah_num, v)
    ]
    for i in range(0, len(word_buttons), 5):
        rows.append(word_buttons[i:i + 5])
    if show_interp:
        interp_buttons, seen = [], set()
        for v in verse_nums:
            sec = get_section(surah_num, v)
            if sec and sec["from"] not in seen:
                seen.add(sec["from"])
                label = str(sec["from"]) if sec["from"] == sec["to"] else f"{sec['from']}-{sec['to']}"
                interp_buttons.append(InlineKeyboardButton(f"📚 {label}", callback_data=f"tfi_{surah_num}_{v}"))
        for i in range(0, len(interp_buttons), 4):
            rows.append(interp_buttons[i:i + 4])
    return rows


def tafsir_nav_markup(kind: str, surah_num: int, verse_num: int, page: int, total: int):
    if total <= 1:
        return None
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ മുൻപത്തെ", callback_data=f"{kind}_{surah_num}_{verse_num}_{page - 1}"))
    nav.append(InlineKeyboardButton(page_label(page + 1, total), callback_data="noop"))
    if page < total - 1:
        nav.append(InlineKeyboardButton("അടുത്തത് ➡️", callback_data=f"{kind}_{surah_num}_{verse_num}_{page + 1}"))
    return InlineKeyboardMarkup([nav])


async def tafsir_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """tfw_S_V / tfi_S_V send a new message; tfw_S_V_P / tfi_S_V_P turn the page of that message."""
    register_interaction(update)
    query = update.callback_query
    parts = query.data.split("_")
    try:
        kind = parts[0]
        surah_num, verse_num = int(parts[1]), int(parts[2])
        page = int(parts[3]) if len(parts) > 3 else None
    except (IndexError, ValueError):
        await query.answer()
        return

    surah_name = SURAH_NAMES.get(surah_num, "")
    if kind == "tfw":
        pages = word_meaning_pages(surah_num, verse_num, surah_name)
    else:
        pages = interpretation_pages(surah_num, verse_num, surah_name)
    if not pages:
        await query.answer("ക്ഷമിക്കണം, ഈ ആയത്തിന് ഇത് ലഭ്യമല്ല. Not available.", show_alert=True)
        return

    if page is not None:
        # page navigation inside a tafsir message
        page = max(0, min(page, len(pages) - 1))
        await query.answer()
        try:
            await query.edit_message_text(
                text=pages[page],
                parse_mode="HTML",
                reply_markup=tafsir_nav_markup(kind, surah_num, verse_num, page, len(pages)),
            )
        except BadRequest as e:
            logger.warning(f"Tafsir page edit failed: {e}")
        return

    # Button under a verse: send the first page as a new message.
    # Messages sent through inline mode have no chat, so fall back to the user's private chat.
    chat_id = query.message.chat_id if query.message else query.from_user.id
    try:
        await context.bot.send_message(
            chat_id=chat_id,
            text=pages[0],
            parse_mode="HTML",
            reply_markup=tafsir_nav_markup(kind, surah_num, verse_num, 0, len(pages)),
        )
        await query.answer()
    except Forbidden:
        await query.answer(
            "ദയവായി ആദ്യം ബോട്ട് തുറന്ന് /start അമർത്തുക. Please start the bot first.",
            show_alert=True,
        )
    except Exception as e:
        logger.error(f"Error sending tafsir: {e}")
        await query.answer("ക്ഷമിക്കണം, ഒരു പിശക് സംഭവിച്ചു. Something went wrong.", show_alert=True)


async def noop_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()


# ---------------------------------------------------------------- search

SEARCHES = OrderedDict()  # search id -> result of search.search(); buttons refer to these
SEARCH_LIMIT = 500
RESULTS_PER_PAGE = 4


def result_label(hit: dict) -> str:
    verses = str(hit["from"]) if hit["from"] == hit["to"] else f"{hit['from']}-{hit['to']}"
    return f"{hit['surah']}:{verses}"


def search_page(sid: str, page: int) -> tuple[str, InlineKeyboardMarkup]:
    """One page of search results: the matching lines, and buttons to open each passage."""
    found = SEARCHES[sid]
    results = found["results"]
    total = (len(results) + RESULTS_PER_PAGE - 1) // RESULTS_PER_PAGE
    page = max(0, min(page, total - 1))

    lines = [f"🔎 <b>{html.escape(found['query'])}</b>"]
    if total > 1:
        lines.append(page_label(page + 1, total))
    if found["topics"]:
        lines.append("വിഷയസൂചിക: " + html.escape(", ".join(found["topics"])))
    if found["partial"]:
        lines.append("<i>എല്ലാ വാക്കുകളും ഒരുമിച്ചുള്ള ഭാഗം കണ്ടില്ല; ഏറ്റവും അടുത്തവ താഴെ.</i>")

    keyboard = []
    first = page * RESULTS_PER_PAGE
    for idx in range(first, min(first + RESULTS_PER_PAGE, len(results))):
        hit = results[idx]
        kind = "പരിഭാഷ" if hit["kind"] == "tr" else "വ്യാഖ്യാനം"
        if hit.get("some") and not found["partial"]:
            kind += ", ചില വാക്കുകൾ മാത്രം"
        name = html.escape(SURAH_NAMES.get(hit["surah"], ""))
        lines.append(
            f"\n<b>{idx + 1}. സൂറ {hit['surah']}. {name}, ആയത്ത് {result_label(hit)}</b> ({kind})\n"
            f"{search.snippet(hit)}"
        )
        row = [InlineKeyboardButton(f"{idx + 1}. ആയത്ത് {result_label(hit)}", callback_data=f"sr_{sid}_v_{idx}")]
        if has_tafsir(hit["surah"]) and get_section(hit["surah"], hit["from"]):
            row.append(InlineKeyboardButton(f"{idx + 1}. വ്യാഖ്യാനം", callback_data=f"sr_{sid}_i_{idx}"))
        keyboard.append(row)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ മുൻപത്തെ", callback_data=f"sr_{sid}_p_{page - 1}"))
    if page < total - 1:
        nav.append(InlineKeyboardButton("അടുത്തത് ➡️", callback_data=f"sr_{sid}_p_{page + 1}"))
    if nav:
        keyboard.append(nav)
    return "\n".join(lines), InlineKeyboardMarkup(keyboard)


async def run_search(update: Update, query_text: str):
    found = await asyncio.to_thread(search.search, query_text)
    if not found["results"]:
        logger.info(f"Search with no results: {found['query']}")  # candidates for data/topics.txt
        await update.message.reply_text(
            "ക്ഷമിക്കണം, ഒന്നും കണ്ടെത്തിയില്ല. വേറെ വാക്കുകൾ ഉപയോഗിച്ചു നോക്കൂ.\n"
            "ഉദാഹരണം: നോമ്പ്, ബദ്ർ യുദ്ധം, അർശിന്റെ തണൽ"
        )
        return
    sid = uuid.uuid4().hex[:10]
    SEARCHES[sid] = found
    while len(SEARCHES) > SEARCH_LIMIT:
        SEARCHES.popitem(last=False)
    text, markup = search_page(sid, 0)
    await update.message.reply_text(text=text, reply_markup=markup, parse_mode="HTML")


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query_text = " ".join(context.args or [])
    if not query_text:
        await update.message.reply_text(
            "തിരയേണ്ട വിഷയം കൂടി അയക്കൂ.\nഉദാഹരണം: /search നോമ്പ്"
        )
        return
    await run_search(update, query_text)


def verse_keyboard(surah: int, verse_nums: list[int], show_interp: bool) -> list:
    """Tafsir and audio buttons shown under a verse message."""
    keyboard = tafsir_buttons(surah, verse_nums, show_interp)
    audio_buttons = [
        InlineKeyboardButton(f"🔊 {v}", callback_data=f"qiraat_play_{surah}_{v}")
        for v in verse_nums if MALAYALAM.get(surah, {}).get(v) or ARABIC.get(surah, {}).get(v)
    ]
    for i in range(0, len(audio_buttons), 5):
        keyboard.append(audio_buttons[i:i + 5])
    return keyboard


def search_interp_markup(sid: str, idx: int, page: int, total: int):
    if total <= 1:
        return None
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ മുൻപത്തെ", callback_data=f"sr_{sid}_i_{idx}_{page - 1}"))
    nav.append(InlineKeyboardButton(page_label(page + 1, total), callback_data="noop"))
    if page < total - 1:
        nav.append(InlineKeyboardButton("അടുത്തത് ➡️", callback_data=f"sr_{sid}_i_{idx}_{page + 1}"))
    return InlineKeyboardMarkup([nav])


async def search_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """sr_ID_p_PAGE turns the result list; sr_ID_v_N opens the verses; sr_ID_i_N[_PAGE] the interpretation."""
    register_interaction(update)
    query = update.callback_query
    parts = query.data.split("_")
    sid, action, number = parts[1], parts[2], int(parts[3])
    found = SEARCHES.get(sid)
    if not found:
        await query.answer("ഈ സെർച്ച് ഫലം പഴയതായി. ദയവായി വീണ്ടും തിരയൂ.", show_alert=True)
        return

    if action == "p":
        await query.answer()
        text, markup = search_page(sid, number)
        try:
            await query.edit_message_text(text=text, reply_markup=markup, parse_mode="HTML")
        except BadRequest as e:
            logger.warning(f"Search page edit failed: {e}")
        return

    hit = found["results"][number]
    surah = hit["surah"]
    if action == "v":
        verses = list(range(hit["from"], min(hit["to"], hit["from"] + 29) + 1))
        user_id = query.from_user.id
        await query.answer()
        for text, shown in format_verses(surah, verses, get_pref(user_id)):
            keyboard = verse_keyboard(surah, shown, get_tafsir_pref(user_id)) if shown else []
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=text,
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None,
            )
        return

    # interpretation with the searched words in bold, opened at the page that has most of them
    pages = interpretation_pages(surah, hit["from"], SURAH_NAMES.get(surah, ""))
    if not pages:
        await query.answer("ക്ഷമിക്കണം, ഇത് ലഭ്യമല്ല. Not available.", show_alert=True)
        return
    turning = len(parts) > 4
    page = max(0, min(int(parts[4]), len(pages) - 1)) if turning else search.best_page(pages, hit["patterns"])
    text = search.highlight_page(pages[page], hit["patterns"])
    markup = search_interp_markup(sid, number, page, len(pages))
    await query.answer()
    try:
        if turning:
            await query.edit_message_text(text=text, parse_mode="HTML", reply_markup=markup)
        else:
            await context.bot.send_message(
                chat_id=query.message.chat_id, text=text, parse_mode="HTML", reply_markup=markup
            )
    except BadRequest as e:
        logger.warning(f"Search interpretation failed: {e}")


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    name = escape_markdown(update.effective_user.first_name)
    await update.message.reply_text(
        f"അസ്സലാമു അലൈക്കും {name}!\n\n"
        "ഖുർആൻ ആയത്തുകൾ വായിക്കാൻ "
        "സൂറ നമ്പർ:ആയത്ത് നമ്പർ എന്ന് അയക്കൂ\n\n"
        "ഉദാഹരണം: 1:1 അല്ലെങ്കിൽ 2:255\n\n"
        "ഓരോ ആയത്തിനും താഴെയുള്ള 📖 വാക്കർത്ഥം, 📚 വ്യാഖ്യാനം ബട്ടണുകൾ അമർത്തി "
        "അമാനി മൗലവിയുടെ തഫ്സീർ വായിക്കാം.\n\n"
        "🔎 *പുതിയത്: വിഷയം തിരയാം (ബീറ്റ)*\n"
        "ആയത്ത് നമ്പർ അറിയില്ലെങ്കിൽ വാക്കോ വിഷയമോ അയക്കൂ.\n"
        "ഉദാഹരണം: നോമ്പ്, ബദ്ർ യുദ്ധത്തിലെ ബന്ദികൾ, അർശിന്റെ തണൽ\n\n"
        "/help - സഹായം\n"
        "/search - വിഷയം തിരയുക\n"
        "/settings - ഭാഷ & ഖാരിയെ (ഓഡിയോ) തിരഞ്ഞെടുക്കുക\n"
        "/qiraat - ഖിറാഅത്ത് മോഡ് (ഓഡിയോ സഹിതം ഓതാൻ)",
        parse_mode="Markdown",
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    await update.message.reply_text(
        "ആയത്ത് വായിക്കാൻ സൂറ:ആയത്ത് അയക്കൂ\n"
        "ഉദാ: 1:1 അല്ലെങ്കിൽ 2:255\n\n"
        "തുടർച്ചയായ വായനയ്ക്ക്:\n"
        "2:22-26 അല്ലെങ്കിൽ 23:24,25,26\n\n"
        "🔎 വിഷയം തിരയാൻ (ബീറ്റ):\n"
        "വാക്കോ വാചകമോ അയക്കൂ. ഉദാ: നോമ്പ്, ബദ്ർ യുദ്ധത്തിലെ ബന്ദികൾ, അർശിന്റെ തണൽ\n"
        "ഗ്രൂപ്പുകളിൽ: /search നോമ്പ്\n"
        "ഫലത്തിന് താഴെയുള്ള ബട്ടണുകൾ അമർത്തി ആയത്തും വ്യാഖ്യാനവും തുറക്കാം. "
        "ബീറ്റ ആയതിനാൽ ചില ഫലങ്ങൾ ബന്ധമില്ലാത്തതാകാം.\n\n"
        "ഖിറാഅത്ത് മോഡ്: /qiraat (ആയത്തുകൾ ഓതി കേൾക്കാനുള്ള ഓഡിയോ ബട്ടണുകൾ സഹിതം)\n"
        "തഫ്സീർ (അമാനി മൗലവി): ആയത്തിന് താഴെയുള്ള 📖 വാക്കർത്ഥം / 📚 വ്യാഖ്യാനം ബട്ടണുകൾ അമർത്തുക\n\n"
        "/settings - ഭാഷ, ഖാരി (Reciter), വ്യാഖ്യാനം ON/OFF എന്നിവ മാറ്റാം\n\n"
        "Inline: @quranmlbot 2:255"
    )


def settings_keyboard(user_id: int) -> list:
    tafsir_state = "ON ✅" if get_tafsir_pref(user_id) else "OFF ❌"
    return [
        [InlineKeyboardButton("🌐 ഭാഷ തിരഞ്ഞെടുക്കുക (Choose Language)", callback_data="settings_lang")],
        [InlineKeyboardButton("🎙️ ഖാരിയെ തിരഞ്ഞെടുക്കുക (Choose Reciter)", callback_data="settings_qari")],
        [InlineKeyboardButton(f"📚 വ്യാഖ്യാനം (Interpretation): {tafsir_state}", callback_data="settings_tafsir")],
    ]


async def settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    keyboard = settings_keyboard(update.effective_user.id)
    await update.message.reply_text(
        "ക്രമീകരണങ്ങൾ തിരഞ്ഞെടുക്കുക / Settings:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def settings_main_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query = update.callback_query
    await query.answer()
    keyboard = settings_keyboard(update.effective_user.id)
    await query.edit_message_text(
        "ക്രമീകരണങ്ങൾ തിരഞ്ഞെടുക്കുക / Settings:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def settings_lang_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    current = get_pref(user_id)
    keyboard = [
        [InlineKeyboardButton(
            "മലയാളം മാത്രം" + (" ✅" if current == "malayalam" else ""),
            callback_data="pref_malayalam",
        )],
        [InlineKeyboardButton(
            "അറബിക് മാത്രം" + (" ✅" if current == "arabic" else ""),
            callback_data="pref_arabic",
        )],
        [InlineKeyboardButton(
            "രണ്ടും / Both" + (" ✅" if current == "both" else ""),
            callback_data="pref_both",
        )],
        [InlineKeyboardButton("⬅️ ബാക്ക് (Back)", callback_data="settings_main")],
    ]
    await query.edit_message_text(
        "ഭാഷ തിരഞ്ഞെടുക്കുക / Choose Language:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def settings_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query = update.callback_query
    await query.answer()
    pref_map = {
        "pref_malayalam": "malayalam",
        "pref_arabic": "arabic",
        "pref_both": "both",
    }
    label_map = {
        "malayalam": "മലയാളം മാത്രം",
        "arabic": "അറബിക് മാത്രം",
        "both": "രണ്ടും / Both",
    }
    chosen = pref_map.get(query.data, "both")
    set_pref(query.from_user.id, chosen)
    keyboard = [[InlineKeyboardButton("⬅️ ബാക്ക് (Back)", callback_data="settings_lang")]]
    await query.edit_message_text(
        f"തിരഞ്ഞെടുത്തു: {label_map[chosen]}\n\n"
        "ഇനി ആയത്ത് നമ്പർ അയക്കൂ. ഉദാ: 2:255",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def settings_tafsir_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query = update.callback_query
    await query.answer()
    current = get_tafsir_pref(query.from_user.id)
    keyboard = [
        [InlineKeyboardButton("ON - വ്യാഖ്യാനം കാണിക്കുക" + (" ✅" if current else ""), callback_data="tafsir_on")],
        [InlineKeyboardButton("OFF - വ്യാഖ്യാനം വേണ്ട" + (" ✅" if not current else ""), callback_data="tafsir_off")],
        [InlineKeyboardButton("⬅️ ബാക്ക് (Back)", callback_data="settings_main")],
    ]
    await query.edit_message_text(
        "📚 അമാനി മൗലവിയുടെ വ്യാഖ്യാനം (തഫ്സീർ) ആയത്തുകളുടെ കൂടെ വേണോ?\n"
        "Show the interpretation button with verses?\n\n"
        "(📖 വാക്കർത്ഥം ബട്ടൺ എപ്പോഴും ഉണ്ടാകും.)",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def tafsir_toggle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query = update.callback_query
    await query.answer()
    enabled = query.data == "tafsir_on"
    set_tafsir_pref(query.from_user.id, enabled)
    keyboard = [[InlineKeyboardButton("⬅️ ബാക്ക് (Back)", callback_data="settings_main")]]
    await query.edit_message_text(
        ("വ്യാഖ്യാനം ON ആക്കി. ആയത്തുകൾക്ക് താഴെ 📚 വ്യാഖ്യാനം ബട്ടൺ കാണാം."
         if enabled else
         "വ്യാഖ്യാനം OFF ആക്കി. ഇനി 📚 വ്യാഖ്യാനം ബട്ടൺ കാണിക്കില്ല."),
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def settings_qari_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    current = get_qari(user_id)
    
    qari_options = [
        ("Mishary Rashid Alafasy", "Alafasy_128kbps"),
        ("Abdurrahmaan As-Sudais", "Abdurrahmaan_As-Sudais_192kbps"),
        ("Saad Al-Ghamdi", "Ghamadi_40kbps"),
        ("Mahmoud Khalil Al-Husary", "Husary_128kbps"),
    ]
    
    keyboard = []
    for name, code in qari_options:
        tick = " ✅" if current == code else ""
        keyboard.append([InlineKeyboardButton(name + tick, callback_data=f"qari_{code}")])
    
    keyboard.append([InlineKeyboardButton("⬅️ ബാക്ക് (Back)", callback_data="settings_main")])
    await query.edit_message_text(
        "ഖാരിയെ തിരഞ്ഞെടുക്കുക / Choose Reciter:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def qari_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query = update.callback_query
    await query.answer()
    code = query.data.replace("qari_", "")
    set_qari(query.from_user.id, code)
    
    qari_names = {
        "Alafasy_128kbps": "Mishary Rashid Alafasy",
        "Abdurrahmaan_As-Sudais_192kbps": "Abdurrahmaan As-Sudais",
        "Ghamadi_40kbps": "Saad Al-Ghamdi",
        "Husary_128kbps": "Mahmoud Khalil Al-Husary",
    }
    
    name = qari_names.get(code, "Mishary Rashid Alafasy")
    keyboard = [[InlineKeyboardButton("⬅️ ബാക്ക് (Back)", callback_data="settings_qari")]]
    await query.edit_message_text(
        f"ഖാരിയെ തിരഞ്ഞെടുത്തു: {name}\n\n"
        "ഇനി ഖിറാഅത്ത് മോഡിൽ നിങ്ങൾക്ക് ഈ ഖാരിയുടെ ശബ്ദം കേൾക്കാം.",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    # Intercept manual typed "/qira..." command
    if text.startswith("/qira"):
        await qiraat_command(update, context)
        return

    # Check if user is in a state (e.g. awaiting_surah)
    state_data = USER_STATE.get(user_id)
    if state_data and state_data.get("state") == "awaiting_surah":
        try:
            surah_num = int(text)
            if 1 <= surah_num <= 114:
                # Clear state
                USER_STATE.pop(user_id, None)
                pref = get_pref(user_id)
                text_content, reply_markup = get_qiraat_page(surah_num, 1, pref)
                await update.message.reply_text(
                    text=text_content,
                    reply_markup=reply_markup,
                    parse_mode="Markdown",
                )
                return
            else:
                await update.message.reply_text(
                    "ദയവായി 1 നും 114 നും ഇടയിലുള്ള ഒരു നമ്പർ നൽകുക.\n"
                    "Please enter a number between 1 and 114."
                )
                return
        except ValueError:
            # If it contains ":", maybe they want to search instead.
            if ":" in text:
                USER_STATE.pop(user_id, None)
                # Fall through to parse query below
            else:
                await update.message.reply_text(
                    "ദയവായി ശരിയായ സൂറ നമ്പർ നൽകുക (1 - 114).\n"
                    "Please enter a valid Surah number (1 - 114)."
                )
                return

    surah, verses = parse_query(text)
    if surah is None:
        # words instead of a verse number: search. In groups only /search does this,
        # so that ordinary conversation is not answered with search results.
        if update.effective_chat.type == "private" and search.is_searchable(text):
            await run_search(update, text)
            return
        await update.message.reply_text(
            "ദയവായി ശരിയായ ഫോർമാറ്റ് ഉപയോഗിക്കൂ.\n"
            "ഉദാഹരണം: 1:1 അല്ലെങ്കിൽ 2:255\n"
            "തുടർച്ചയായ വായനയ്ക്ക്: 2:22-26 അല്ലെങ്കിൽ 23:24,25,26"
        )
        return
        
    pref = get_pref(user_id)
    show_interp = get_tafsir_pref(user_id)
    formatted_messages = format_verses(surah, verses, pref)
    for msg_text, msg_verses in formatted_messages:
        keyboard = verse_keyboard(surah, msg_verses, show_interp) if msg_verses else []

        reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
        await update.message.reply_text(
            text=msg_text,
            reply_markup=reply_markup,
            parse_mode="Markdown"
        )


async def inline_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    query_text = update.inline_query.query.strip()
    user_id = update.inline_query.from_user.id
    results = []
    if query_text:
        surah, verses = parse_query(query_text)
        if surah is not None:
            pref = get_pref(user_id)
            formatted_list = format_verses(surah, verses, pref)
            response = "\n\n".join([item[0] for item in formatted_list])
            if len(response) > 4000:
                response = response[:3900] + "\n\n...(Truncated due to Telegram limit)"
            
            surah_name = SURAH_NAMES.get(surah, f"Surah {surah}")
            
            first_verse = verses[0]
            ml_text = MALAYALAM.get(surah, {}).get(first_verse, "")
            
            if len(verses) == 1:
                verses_title = f"{verses[0]}"
            else:
                is_contiguous = True
                for i in range(len(verses) - 1):
                    if verses[i+1] != verses[i] + 1:
                        is_contiguous = False
                        break
                if is_contiguous:
                    verses_title = f"{verses[0]}-{verses[-1]}"
                else:
                    verses_title = ",".join(map(str, verses))
            
            # Create inline keyboard for inline query message
            keyboard = []
            all_verses = []
            for item in formatted_list:
                all_verses.extend(item[1])
            # Limit inline query audio buttons to first 10 verses to avoid large keyboard
            all_verses = all_verses[:10]
            
            audio_buttons = []
            for v in all_verses:
                if MALAYALAM.get(surah, {}).get(v) or ARABIC.get(surah, {}).get(v):
                    audio_buttons.append(InlineKeyboardButton(f"🔊 {v}", callback_data=f"qiraat_play_{surah}_{v}"))
            if audio_buttons:
                for i in range(0, len(audio_buttons), 5):
                    keyboard.append(audio_buttons[i:i+5])
            keyboard = tafsir_buttons(surah, all_verses, get_tafsir_pref(user_id)) + keyboard
            
            reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
            
            results.append(
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title=f"{surah_name} {surah}:{verses_title}",
                    description=ml_text[:80] if ml_text else "വചന പരിഭാഷ കാണുക",
                    input_message_content=InputTextMessageContent(
                        response, parse_mode="Markdown"
                    ),
                    reply_markup=reply_markup,
                )
            )
    await update.inline_query.answer(results, cache_time=30)


async def qiraat_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    user_id = update.effective_user.id
    USER_STATE[user_id] = {"state": "awaiting_surah"}
    await update.message.reply_text(
        "ദയവായി സൂറയുടെ നമ്പർ നൽകുക (1 - 114):\n"
        "Please enter the Surah number (1 - 114):"
    )


async def qiraat_page_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    parts = query.data.split("_")
    if len(parts) != 4:
        return
    
    try:
        surah_num = int(parts[2])
        start_verse = int(parts[3])
    except ValueError:
        return
    
    user_id = query.from_user.id
    pref = get_pref(user_id)
    text_content, reply_markup = get_qiraat_page(surah_num, start_verse, pref)
    
    try:
        await query.edit_message_text(
            text=text_content,
            reply_markup=reply_markup,
            parse_mode="Markdown",
        )
    except Exception as e:
        logger.error(f"Error editing message: {e}")


async def qiraat_play_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("ഓഡിയോ ലോഡ് ചെയ്യുന്നു... Loading audio...")
    
    parts = query.data.split("_")
    if len(parts) != 4:
        return
    
    try:
        surah_num = int(parts[2])
        verse_num = int(parts[3])
    except ValueError:
        return
        
    user_id = query.from_user.id
    qari = get_qari(user_id)
    
    # Construct everyayah URL (3-digit zero padded format)
    audio_url = f"https://www.everyayah.com/data/{qari}/{surah_num:03d}{verse_num:03d}.mp3"
    
    surah_name = SURAH_NAMES.get(surah_num, f"Surah {surah_num}")
    
    qari_names = {
        "Alafasy_128kbps": "Mishary Rashid Alafasy",
        "Abdurrahmaan_As-Sudais_192kbps": "Abdurrahmaan As-Sudais",
        "Ghamadi_40kbps": "Saad Al-Ghamdi",
        "Husary_128kbps": "Mahmoud Khalil Al-Husary",
    }
    qari_name = qari_names.get(qari, "Mishary Rashid Alafasy")
    
    caption = f"📖 സൂറത്ത് {surah_name} ({surah_num}:{verse_num})\n🎙️ {qari_name}"
    
    # Fallback to query.from_user.id if message is None (triggered via inline query)
    chat_id = query.message.chat_id if query.message else query.from_user.id
    
    try:
        await context.bot.send_audio(
            chat_id=chat_id,
            audio=audio_url,
            caption=caption,
            title=f"Verse {surah_num}:{verse_num}",
            performer=surah_name
        )
    except Exception as e:
        logger.error(f"Error sending audio: {e}")
        await context.bot.send_message(
            chat_id=chat_id,
            text="ക്ഷമിക്കണം, ഈ ആയത്തിന്റെ ഓഡിയോ ലഭ്യമല്ല. Audio not available."
        )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("ഉങ്ങൾക്ക് ഈ കമാൻഡ് ഉപയോഗിക്കാൻ അനുമതിയില്ല. Access denied.")
        return

    users = get_all_users()
    await update.message.reply_text(
        f"📊 *Bot Statistics*\n\n"
        f"Total Registered Users: {len(users)}",
        parse_mode="Markdown"
    )


async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("ഉങ്ങൾക്ക് ഈ കമാൻഡ് ഉപയോഗിക്കാൻ അനുമതിയില്ല. Access denied.")
        return

    if not os.path.exists(DB_PATH):
        await update.message.reply_text("ഡാറ്റാബേസ് ഫയൽ കണ്ടെത്തിയില്ല. Database file not found.")
        return

    try:
        with open(DB_PATH, "rb") as db_file:
            await update.message.reply_document(
                document=db_file,
                filename=DB_PATH,
                caption="Here is the backup of the bot database."
            )
    except Exception as e:
        logger.error(f"Error sending backup: {e}")
        await update.message.reply_text(f"Error backup: {str(e)}")


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register_interaction(update)
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("ഉങ്ങൾക്ക് ഈ കമാൻഡ് ഉപയോഗിക്കാൻ അനുമതിയില്ല. Access denied.")
        return

    text_to_send = ""
    if context.args:
        text_to_send = " ".join(context.args)
    
    if not text_to_send:
        await update.message.reply_text(
            "ദയവായി ബ്രോഡ്കാസ്റ്റ് ചെയ്യേണ്ട സന്ദേശം നൽകുക.\n"
            "Format: `/broadcast Your message here`",
            parse_mode="Markdown"
        )
        return

    users = get_all_users()
    if not users:
        await update.message.reply_text("അംഗങ്ങൾ ആരും തന്നെ ഇല്ല. No users registered.")
        return

    status_msg = await update.message.reply_text(f"Starting broadcast to {len(users)} users...")

    success = 0
    failed = 0
    for u_id in users:
        try:
            await context.bot.send_message(chat_id=u_id, text=text_to_send)
            success += 1
        except Exception as e:
            logger.warning(f"Failed to send broadcast to {u_id}: {e}")
            failed += 1

    await status_msg.edit_text(
        f"📢 *Broadcast Completed*\n\n"
        f"Total Target Users: {len(users)}\n"
        f"Successfully Sent: {success}\n"
        f"Failed / Blocked: {failed}",
        parse_mode="Markdown"
    )


def main():
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise ValueError("BOT_TOKEN environment variable is not set!")

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("settings", settings))
    app.add_handler(CommandHandler("search", search_command))
    app.add_handler(CallbackQueryHandler(search_callback, pattern=r"^sr_[0-9a-f]+_[pvi]_\d+(_\d+)?$"))
    app.add_handler(CommandHandler("qiraat", qiraat_command))
    app.add_handler(CommandHandler("qira_at", qiraat_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("backup", backup_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))
    app.add_handler(CallbackQueryHandler(settings_callback, pattern="^pref_"))
    app.add_handler(CallbackQueryHandler(settings_main_callback, pattern="^settings_main$"))
    app.add_handler(CallbackQueryHandler(settings_lang_callback, pattern="^settings_lang$"))
    app.add_handler(CallbackQueryHandler(settings_qari_callback, pattern="^settings_qari$"))
    app.add_handler(CallbackQueryHandler(qari_callback, pattern="^qari_"))
    app.add_handler(CallbackQueryHandler(settings_tafsir_callback, pattern="^settings_tafsir$"))
    app.add_handler(CallbackQueryHandler(tafsir_toggle_callback, pattern="^tafsir_(on|off)$"))
    app.add_handler(CallbackQueryHandler(tafsir_callback, pattern=r"^tf[wi]_\d+_\d+(_\d+)?$"))
    app.add_handler(CallbackQueryHandler(noop_callback, pattern="^noop$"))
    app.add_handler(CallbackQueryHandler(qiraat_page_callback, pattern="^qiraat_page_"))
    app.add_handler(CallbackQueryHandler(qiraat_play_callback, pattern="^qiraat_play_"))
    app.add_handler(InlineQueryHandler(inline_query))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # open the encrypted tafsir now, so a missing or wrong AMANI_KEY shows in the logs at startup
    logger.info(f"Amani tafsir available: {tafsir_available()}")
    search.init(MALAYALAM)
    logger.info("Bot is running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
