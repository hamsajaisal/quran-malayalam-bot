"""Amani Moulavi tafsir (വിശുദ്ധ ഖുർആൻ വിവരണം) data access and message rendering.

The tafsir is copyrighted and used with the publishers' permission, so the repository
holds it only encrypted: data/amani.enc is a Fernet-encrypted zip of one JSON file per
surah (NNN.json), made by tools/pack_amani.py. The bot decrypts it in memory with the
key in the AMANI_KEY environment variable. Without the key the tafsir buttons are hidden.
For local development, AMANI_DIR may instead point to a folder of the plain JSON files.

Each surah file:
    {"n": 2, "name": "...", "meta": "...", "intro": "...",
     "sections": [{"from": 1, "to": 5, "interp": "...", "notes": ["[1] ...", ...]}, ...],
     "words": {"1": [["arabic", "malayalam"], ...], ...},
     "tr": {"1": "Amani translation of the verse", ...}}

Verse numbers follow the standard (Hafs) numbering used by quran.json/arabic.json.
Surah files are parsed lazily and a few are kept in memory.
"""
import html
import io
import json
import logging
import os
import zipfile
from functools import lru_cache

logger = logging.getLogger(__name__)

ENC_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "amani.enc")
PAGE_LIMIT = 3500  # characters of body text per Telegram message (hard limit is 4096)
SOURCE_LINE = "— മുഹമ്മദ് അമാനി മൗലവി, വിശുദ്ധ ഖുർആൻ വിവരണം"


class _Store:
    """Gives the raw bytes of NNN.json, from the plain folder or the decrypted archive."""

    def __init__(self):
        self.names = set()
        self._zip = None
        self._dir = None
        plain_dir = os.environ.get("AMANI_DIR", "").strip()
        key = os.environ.get("AMANI_KEY", "").strip()
        if plain_dir and os.path.isdir(plain_dir):
            self._dir = plain_dir
            self.names = {n for n in os.listdir(plain_dir) if n.endswith(".json")}
        elif key and os.path.exists(ENC_PATH):
            try:
                from cryptography.fernet import Fernet, InvalidToken
                with open(ENC_PATH, "rb") as f:
                    raw = Fernet(key.encode()).decrypt(f.read())
                self._zip = zipfile.ZipFile(io.BytesIO(raw))
                self.names = set(self._zip.namelist())
            except (InvalidToken, ValueError) as e:
                logger.error(f"AMANI_KEY does not open data/amani.enc ({type(e).__name__}); tafsir disabled")
            except Exception as e:
                logger.error(f"Could not load the tafsir data: {e}; tafsir disabled")
        else:
            logger.warning("AMANI_KEY is not set; tafsir (വാക്കർത്ഥം / വ്യാഖ്യാനം) disabled")
        if self.names:
            logger.info(f"Amani tafsir loaded: {len(self.names)} files")

    def read(self, name: str):
        if name not in self.names:
            return None
        if self._dir:
            with open(os.path.join(self._dir, name), "rb") as f:
                return f.read()
        return self._zip.read(name)


_store = None


def _get_store() -> _Store:
    global _store
    if _store is None:
        _store = _Store()
    return _store


@lru_cache(maxsize=16)
def load_surah(surah_num: int):
    try:
        raw = _get_store().read(f"{surah_num:03d}.json")
        return json.loads(raw.decode("utf-8")) if raw else None
    except (OSError, ValueError, KeyError) as e:
        logger.error(f"Error reading tafsir for surah {surah_num}: {e}")
        return None


def is_available() -> bool:
    return bool(_get_store().names)


def has_tafsir(surah_num: int) -> bool:
    return 1 <= surah_num <= 114 and f"{surah_num:03d}.json" in _get_store().names


def get_section(surah_num: int, verse_num: int):
    """The interpretation section that covers this verse, or None."""
    data = load_surah(surah_num)
    if not data:
        return None
    for sec in data.get("sections", []):
        if sec["from"] <= verse_num <= sec["to"]:
            return sec
    return None


def get_words(surah_num: int, verse_num: int) -> list:
    data = load_surah(surah_num)
    if not data:
        return []
    return data.get("words", {}).get(str(verse_num), [])


def _split_long(text: str, limit: int) -> list:
    """Split one over-long paragraph at sentence ends, else at spaces."""
    out = []
    while len(text) > limit:
        cut = -1
        for sep in (". ", "? ", "! ", "; ", ", ", " "):
            cut = text.rfind(sep, 0, limit)
            if cut > limit // 3:
                cut += len(sep)
                break
        if cut <= 0:
            cut = limit
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        out.append(text)
    return out


def paginate(paragraphs: list, limit: int = PAGE_LIMIT) -> list:
    """Join paragraphs into pages of at most `limit` characters (paragraphs kept whole when possible)."""
    pages, cur = [], ""
    for para in paragraphs:
        for piece in _split_long(para, limit):
            if cur and len(cur) + 2 + len(piece) > limit:
                pages.append(cur)
                cur = piece
            else:
                cur = f"{cur}\n\n{piece}" if cur else piece
    if cur:
        pages.append(cur)
    return pages or [""]


def page_label(page: int, total: int) -> str:
    """Page position in words, so screen readers say it clearly (e.g. "പേജ് 1 (ആകെ 4 പേജ്)")."""
    return f"പേജ് {page} (ആകെ {total} പേജ്)"


def _range_label(sec) -> str:
    return str(sec["from"]) if sec["from"] == sec["to"] else f"{sec['from']}-{sec['to']}"


def interpretation_pages(surah_num: int, verse_num: int, surah_name: str = "") -> list:
    """HTML-formatted pages of the interpretation covering this verse (empty list if none)."""
    sec = get_section(surah_num, verse_num)
    if not sec:
        return []
    paras = [p for p in sec.get("interp", "").split("\n\n") if p.strip()]
    if not paras:
        paras = ["ഈ വചനങ്ങൾക്ക് പ്രത്യേക വ്യാഖ്യാനം നൽകിയിട്ടില്ല."]
    body = [html.escape(p) for p in paras]
    notes = sec.get("notes") or []
    if notes:
        body.append("<b>അടിക്കുറിപ്പുകൾ</b>")
        body.extend(html.escape(n) for n in notes)
    pages = paginate(body)
    title = f"സൂറ {surah_num}. {surah_name}" if surah_name else f"സൂറ {surah_num}"
    header = f"<b>📚 വ്യാഖ്യാനം — {html.escape(title)}, ആയത്ത് {_range_label(sec)}</b>"
    total = len(pages)
    out = []
    for i, page in enumerate(pages):
        # the page position comes right after the title, at the top of every page
        head = header + (f"\n{page_label(i + 1, total)}" if total > 1 else "")
        foot = f"\n\n<i>{SOURCE_LINE}</i>" if i == total - 1 else ""
        out.append(f"{head}\n\n{page}{foot}")
    return out


def word_meaning_pages(surah_num: int, verse_num: int, surah_name: str = "") -> list:
    """HTML-formatted pages of the word-by-word meaning of one verse (empty list if none)."""
    words = get_words(surah_num, verse_num)
    if not words:
        return []
    lines = [f"<b>{html.escape(ar)}</b> : {html.escape(ml)}" for ar, ml in words]
    pages, cur = [], ""
    for line in lines:
        if cur and len(cur) + 1 + len(line) > PAGE_LIMIT:
            pages.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    pages.append(cur)
    title = f"സൂറ {surah_num}. {surah_name}" if surah_name else f"സൂറ {surah_num}"
    header = f"<b>📖 വാക്കർത്ഥം — {html.escape(title)}, ആയത്ത് {verse_num}</b>"
    total = len(pages)
    return [
        f"{header}" + (f"\n{page_label(i + 1, total)}" if total > 1 else "") + f"\n\n{p}"
        + (f"\n\n<i>{SOURCE_LINE}</i>" if i == total - 1 else "")
        for i, p in enumerate(pages)
    ]
