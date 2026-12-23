"""Offline topic and phrase search over the translation and the tafsir (no external APIs).

A query is matched in two ways:
  1. the topic index in data/topics.txt (hand-editable: title | other wordings | verses | check words)
  2. word matching over every tafsir section: word endings are stripped, common synonyms and
     spelling variants are added, and passages holding more of the words, closer together, rank first.
Without the tafsir data (no AMANI_KEY) only the public translation in quran.json is searched.
"""
import html
import logging
import math
import os
import re
from functools import lru_cache

import tafsir

logger = logging.getLogger(__name__)

BASE = os.path.dirname(os.path.abspath(__file__))
TOPICS_PATH = os.path.join(BASE, "data", "topics.txt")
MAX_RESULTS = 40
MAX_WORDS = 8
FEW_RESULTS = 12  # below this, partly matching passages are added after the full matches
SNIPPET_BEFORE, SNIPPET_AFTER = 80, 180
ML = r"\u0d00-\u0d7f"

_CHILLU = {"ന്‍": "ൻ", "ര്‍": "ർ", "ല്‍": "ൽ", "ള്‍": "ൾ", "ണ്‍": "ൺ"}
_CHILLU_BASE = {"ൻ": "ന", "ർ": "ര റ", "ൽ": "ല", "ൾ": "ള", "ൺ": "ണ"}


def normalize(text: str) -> str:
    """One spelling for chillu letters, no zero-width joiners."""
    for old, new in _CHILLU.items():
        text = text.replace(old, new)
    return text.replace("\u200c", "").replace("\u200d", "")


# word endings, longest first
_SUFFIXES = sorted("""
ത്തിനെക്കുറിച്ച് ത്തെക്കുറിച്ച് യെക്കുറിച്ച് നെക്കുറിച്ച് ക്കുറിച്ച് ത്തിന്റെ ത്തിലുള്ള ത്തിലെ ത്തിൽ ത്തിനെ ത്തിന് ത്തോട് ത്തെ
ങ്ങളുടെ ങ്ങളിലെ ങ്ങളിൽ ങ്ങളെ ങ്ങൾ കളുടെ കളിലെ കളിൽ കളെ കൾ ന്മാർ ൻമാർ മാർ യുടെ ിന്റെ ന്റെ ുടെ യിലെ യിൽ ിലെ ിൽ
യോടുള്ള ളോടുള്ള ോടുള്ള യോട് ോട് യെ നെ ിന് ക്ക് ും ം ്
""".split(), key=len, reverse=True)


def stem(word: str) -> str:
    for _ in range(2):
        for suf in _SUFFIXES:
            if word.endswith(suf) and len(word) - len(suf) >= 2:
                word = word[: -len(suf)]
                break
        else:
            break
    return word


# Verb and compound endings. A word like this is also looked for without the ending
# ("വിഴുങ്ങിയ" finds "വിഴുങ്ങി"), in addition to its own form.
_VERB_ENDINGS = sorted("""
ുകളില്ലാതെ ില്ലാതെ ിക്കുന്ന ിക്കുക ിക്കണം മാക്കിയ മാക്കി ാക്കി ിച്ചറിയുക ിച്ചു ിച്ച ക്കാൻ ുന്ന ിയ ാതെ ാൻ ുക
""".split(), key=len, reverse=True)


def root(word: str) -> str:
    for ending in _VERB_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


# Each line: words that mean the same for searching.
_SYNONYMS = """
നമസ്കാരം നിസ്കാരം സ്വലാത്ത്
നോമ്പ് വ്രതം സ്വിയാം
സകാത്ത് സക്കാത്ത്
ഹജ്ജ് ഹജ്
ദാനം ദാനധർമ്മം സ്വദഖ
ബന്ദി തടവുകാരൻ തടവുകാർ തടവുപുള്ളി
ബദ്ർ ബദർ
ഉഹ്ദ് ഉഹുദ്
ഖൻദഖ് അഹ്സാബ്
യുദ്ധം ജിഹാദ്
ആയിശ ആയിഷ ആഇശ
ഖദീജ ഖദീജാ
ഫാത്തിമ ഫാത്വിമ
അർശ് അർഷ് സിംഹാസനം
സ്വർഗം സ്വർഗ്ഗം ജന്നത്ത്
നരകം ജഹന്നം
മലക്ക് മാലാഖ
പിശാച് ശൈത്വാൻ ഇബ്‌ലീസ് ഇബ്ലീസ്
പലിശ രിബ
വിവാഹം കല്യാണം നികാഹ്
വിവാഹമോചനം ത്വലാഖ്
സ്ത്രീധനം മഹ്ർ വിവാഹമൂല്യം
ഭാര്യ പത്നി
ഭർത്താവ് ഭർത്താക്കൾ
മാതാപിതാക്കൾ ഉമ്മ ബാപ്പ
അനാഥ യത്തീം
ദരിദ്രൻ സാധു പാവപ്പെട്ട അഗതി
പാപമോചനം ഇസ്തിഗ്ഫാർ
പശ്ചാത്താപം തൗബ
പ്രാർത്ഥന ദുആ
ക്ഷമ സഹനം സ്വബ്ർ
കോപം ദേഷ്യം
അസൂയ ഹസദ്
പരദൂഷണം ഗീബത്ത്
അഹങ്കാരം അഹംഭാവം
കളവ് വ്യാജം
മോഷണം കളവുനടത്തൽ
വ്യഭിചാരം സിനാ
മദ്യം കള്ള് ലഹരി
ചൂതാട്ടം ചൂത്
മരണം മൗത്ത്
ഖബ്ർ ഖബർ ശവക്കുഴി ബർസഖ്
അന്ത്യനാൾ ഖിയാമത്ത് അന്ത്യദിനം
ഏഴു എഴു
തണൽ നിഴൽ
മൂസാ മൂസ
ഈസാ ഈസ
ഇബ്റാഹീം ഇബ്രാഹീം ഇബ്റാഹിം ഇബ്രാഹിം
നൂഹ് നൂഹ
യൂസുഫ് യൂസഫ്
മർയം മറിയം
സുലൈമാൻ സോളമൻ
ദാവൂദ് ദാവീദ്
പള്ളി മസ്ജിദ്
കഅ്ബ കഅബ കഅ്ബാ
ഹിജാബ് പർദ്ദ
"""

_STOPWORDS = set("""
എന്ന എന്ത് എന്താണ് എങ്ങനെ എവിടെ ഏത് ആര് ആരാണ് പറ്റി പറ്റിയുള്ള കുറിച്ച് കുറിച്ചുള്ള സംബന്ധിച്ച സംബന്ധിച്ചുള്ള ആയത്ത് ആയത്തുകൾ
ഖുർആൻ ഖുർആനിൽ ഖുർആനിലെ വചനം വചനങ്ങൾ ഉള്ള ഒരു ആ ഈ എന്നിവ വിഷയം ബന്ധപ്പെട്ട പറയുന്ന പറയുന്നത് ആണ് ഉണ്ടോ വേണം വന്നാൽ ചെയ്യണം ചെയ്യുക
the of in on about
""".split())
_STOP_PREFIXES = ("ലഭിക്ക", "ലഭിച്ച")


def _synonym_table() -> dict:
    table = {}
    for line in normalize(_SYNONYMS).split("\n"):
        stems = tuple(dict.fromkeys(stem(w) for w in line.split()))
        for s in stems:
            table[s] = stems
    return table


SYNONYMS = _synonym_table()


def query_stems(query: str) -> list:
    """The meaningful words of a query, without their endings."""
    words = re.findall(rf"[{ML}\u0600-\u06ffA-Za-z]+", normalize(query))
    kept = [w for w in words if w not in _STOPWORDS and not w.startswith(_STOP_PREFIXES)]
    stems = [stem(w) for w in (kept or words)]
    return list(dict.fromkeys(s for s in stems if len(s) >= 2))[:MAX_WORDS]


def is_searchable(text: str) -> bool:
    return bool(re.search(rf"[{ML}\u0621-\u064a]", text))


_WORD_START = {"വ്രത", "ദേഷ്യ"}  # otherwise found inside "പതിവ്രത", "ഉദ്ദേശ്യം"


def _word_regex(word: str) -> str:
    """A pattern for one stem that accepts its usual spelling variants."""
    last = word[-1]
    tail = ""
    if last in _CHILLU_BASE:
        word = word[:-1]
        tail = "(?:%s|[%s])" % (last, _CHILLU_BASE[last].replace(" ", ""))
    pat = re.escape(word)
    pat = re.sub(r"ർ([ക-ഹ])(?:്\1)?", r"ർ\1(?:്\1)?", pat)  # സ്വർഗം / സ്വർഗ്ഗം
    pat = pat.replace("സ്ക", "സ്(?:ക്)?ക")  # നമസ്കാരം / നമസ്ക്കാരം
    pat = re.sub("[ശഷ]", "[ശഷ]", pat)  # ആയിശ / ആയിഷ
    pat += tail
    # very short stems must start a word, or they match inside unrelated words
    if len(word) + len(tail[:1]) <= 3 or word in _WORD_START:
        pat = rf"(?<![{ML}])" + pat
    if len(word) == 2 and not tail:  # "ആന" must not match "ആനന്ദം"
        pat += "(?!(?![കപ])[ക-ഹ]|[\u0d3e-\u0d4d])"
    return "(?<!\u0d4d)" + pat  # never start in the middle of a conjunct


def group_pattern(word: str):
    words = list(SYNONYMS.get(word, (word,)))
    if root(word) != word:
        words.append(root(word))
    return re.compile("|".join(_word_regex(w) for w in words))


# ---------------------------------------------------------------- corpus

class Unit:
    """One tafsir section (or one verse when there is no tafsir): the thing a result points to."""

    __slots__ = ("surah", "start", "end", "paras", "text")

    def __init__(self, surah, start, end, paras):
        self.surah, self.start, self.end = surah, start, end
        self.paras = paras  # [(kind, verse, normalized text)], kind is "tr" or "interp"
        self.text = "\n".join(p[2] for p in paras)


_corpus = None


def build_corpus(translation: dict) -> list:
    """translation: {surah: {verse: text}} from quran.json."""
    units = []
    for n in sorted(translation):
        verses = translation[n]
        data = None
        if tafsir.has_tafsir(n):
            data = tafsir.load_surah(n)
        if not data:
            units.extend(Unit(n, v, v, [("tr", v, normalize(t))]) for v, t in sorted(verses.items()))
            continue
        for sec in data.get("sections", []):
            paras = []
            for v in range(sec["from"], sec["to"] + 1):
                for text in (data.get("tr", {}).get(str(v)), verses.get(v)):
                    if text:
                        paras.append(("tr", v, normalize(text)))
            for p in sec.get("interp", "").split("\n\n") + (sec.get("notes") or []):
                if p.strip():
                    paras.append(("interp", sec["from"], normalize(p)))
            units.append(Unit(n, sec["from"], sec["to"], paras))
    return units


def init(translation: dict) -> None:
    global _corpus
    _corpus = build_corpus(translation)
    _find_pattern.cache_clear()
    logger.info(f"Search index ready: {len(_corpus)} passages, {len(load_topics())} topics")


@lru_cache(maxsize=256)
def _find_pattern(pattern: str) -> frozenset:
    rx = re.compile(pattern)
    return frozenset(i for i, u in enumerate(_corpus) if rx.search(u.text))


# ---------------------------------------------------------------- topic index

def _parse_ref(ref: str):
    surah, _, verses = ref.strip().partition(":")
    start, _, end = verses.partition("-")
    return int(surah), int(start), int(end or start)


@lru_cache(maxsize=1)
def load_topics() -> tuple:
    topics = []
    if not os.path.exists(TOPICS_PATH):
        return ()
    with open(TOPICS_PATH, encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                title, aliases, refs, check = (part.strip() for part in line.split("|"))
                wordings = [title] + [a for a in aliases.split(";") if a.strip()]
                topics.append({
                    "title": title,
                    "aliases": [frozenset(_canonical(s) for s in query_stems(w)) for w in wordings],
                    "refs": [_parse_ref(r) for r in refs.split(",")],
                    "check": [stem(normalize(c.strip())) for c in check.split(";") if c.strip()],
                })
            except ValueError:
                logger.warning(f"topics.txt line {number} is not in the form title | wordings | refs | words")
    return tuple(topics)


def _canonical(word: str) -> str:
    return SYNONYMS.get(word, (word,))[0]


def match_topics(stems: list, limit: int = 3) -> list:
    """Topics one of whose wordings fits the query; only the best-fitting ones are returned."""
    wanted = frozenset(_canonical(s) for s in stems)
    if not wanted:
        return []
    scored = []
    for topic in load_topics():
        best = (0, 0)
        for alias in topic["aliases"]:
            if not alias:
                continue
            if alias == wanted:
                fit = (len(alias), 2)
            elif alias < wanted and len(alias) * 2 >= len(wanted):
                fit = (len(alias), 1)
            elif len(wanted) >= 2 and wanted < alias:
                fit = (len(wanted), 0)
            else:
                continue
            best = max(best, fit)
        if best[0]:
            scored.append((best, topic))
    if not scored:
        return []
    top = max(s for s, _ in scored)
    return [t for s, t in scored if s == top][:limit]


# ---------------------------------------------------------------- searching

def _closeness(matches: list) -> tuple:
    """(span, start) of the shortest stretch holding one match of every group found."""
    points = sorted((pos, g) for g, positions in enumerate(matches) for pos in positions)
    if not points:
        return 10 ** 9, 0
    need = len({g for _, g in points})
    count, have, left = {}, 0, 0
    best = (10 ** 9, points[0][0])
    for pos, g in points:
        count[g] = count.get(g, 0) + 1
        if count[g] == 1:
            have += 1
        while have == need:
            start, first = points[left]
            if pos - start < best[0]:
                best = (pos - start, start)
            count[first] -= 1
            if count[first] == 0:
                have -= 1
            left += 1
    return best


def _best_paragraph(unit: Unit, patterns: list, weights: list):
    """(words matched, score, paragraph index, position of the match)."""
    best = (0, 0.0, 0, 0)
    for i, (kind, _, text) in enumerate(unit.paras):
        matches = [[m.start() for m in p.finditer(text)] for p in patterns]
        hit = [g for g, m in enumerate(matches) if m]
        if not hit:
            continue
        span, start = _closeness(matches)
        times = sum(len(m) for m in matches)
        score = (sum(weights[g] for g in hit) + 4 / (1 + span / 100)
                 + 2 * times / (times + 2 + len(text) / 600) + (1.0 if kind == "tr" else 0))
        if (len(hit), score) > best[:2]:
            best = (len(hit), score, i, start)
    return best


def _hit(unit: Unit, para: int, pos: int, patterns: list, topic: str = None) -> dict:
    kind, verse, _ = unit.paras[para]
    return {"surah": unit.surah, "from": unit.start, "to": unit.end, "kind": kind,
            "verse": verse, "para": para, "pos": pos, "topic": topic,
            "patterns": [p.pattern for p in patterns]}


def _topic_hits(topic: dict, patterns: list) -> list:
    hits = []
    for surah, start, end in topic["refs"]:
        check = patterns + [re.compile(re.escape(c)) for c in topic["check"]]
        weights = [1.0] * len(check)
        overlapping = [u for u in _corpus if u.surah == surah and u.start <= end and u.end >= start]
        if not overlapping:
            continue
        unit, found = max(((u, _best_paragraph(u, check, weights)) for u in overlapping),
                          key=lambda pair: pair[1][:2])
        hits.append(_hit(unit, found[2], found[3], check, topic["title"]))
    return hits


def search(query: str) -> dict:
    """{"query", "results": [hit...], "topics": [title...], "partial": bool}."""
    if _corpus is None:
        raise RuntimeError("search.init() has not been called")
    stems = query_stems(query)
    out = {"query": query.strip()[:100], "results": [], "topics": [], "partial": False}
    if not stems:
        return out
    patterns = [group_pattern(s) for s in stems]

    seen = set()
    for topic in match_topics(stems):
        out["topics"].append(topic["title"])
        for hit in _topic_hits(topic, patterns):
            key = (hit["surah"], hit["from"])
            if key not in seen:
                seen.add(key)
                out["results"].append(hit)

    found = [_find_pattern(p.pattern) for p in patterns]
    weights = [math.log(1 + len(_corpus) / (1 + len(f))) for f in found]
    coverage = {}
    for f in found:
        for i in f:
            coverage[i] = coverage.get(i, 0) + 1
    if coverage:
        top = max(coverage.values())
        enough = math.ceil(len(patterns) / 2)
        total = sum(weights)

        def rank(units):
            ranked = []
            for i in units:
                words, score, para, pos = _best_paragraph(_corpus[i], patterns, weights)
                ranked.append((words, score, i, para, pos))
            ranked.sort(key=lambda r: (-r[0], -r[1], r[2]))
            return [_hit(_corpus[i], para, pos, patterns) for _, _, i, para, pos in ranked
                    if (_corpus[i].surah, _corpus[i].start) not in seen]

        # first the passages holding the most words; if those are few, add passages
        # holding only some of them: half the words, or the rare ones that say the most
        full = [i for i, n in coverage.items() if n == top and top >= enough]
        hits = rank(full)
        if len(full) < FEW_RESULTS:
            done = set(full)
            some = [i for i, n in coverage.items() if i not in done
                    and (n >= enough or sum(w for w, f in zip(weights, found) if i in f) >= 0.45 * total)]
            extra = rank(some)
            for hit in extra:
                hit["some"] = True
            hits += extra
        out["results"].extend(hits)
        out["partial"] = top < len(patterns) and not out["topics"]
    out["results"] = out["results"][:MAX_RESULTS]
    return out


# ---------------------------------------------------------------- display

def highlight(text: str, patterns: list) -> str:
    """HTML-escape already-normalized text, with every matched word in bold."""
    spans = []
    for pattern in patterns:
        for m in re.finditer(pattern, text):
            end = m.end()
            while end < len(text) and "\u0d00" <= text[end] <= "\u0d7f":
                end += 1
            start = m.start()
            while start > 0 and "\u0d00" <= text[start - 1] <= "\u0d7f":
                start -= 1
            spans.append((start, end))
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out, last = [], 0
    for start, end in merged:
        out.append(html.escape(text[last:start]))
        out.append(f"<b>{html.escape(text[start:end])}</b>")
        last = end
    out.append(html.escape(text[last:]))
    return "".join(out)


def _unit_of(hit: dict) -> Unit:
    return next(u for u in _corpus if u.surah == hit["surah"] and u.start == hit["from"])


def snippet(hit: dict) -> str:
    """The matching part of the passage, with the matched words in bold."""
    text = _unit_of(hit).paras[hit["para"]][2]
    start = max(0, hit["pos"] - SNIPPET_BEFORE)
    end = min(len(text), hit["pos"] + SNIPPET_AFTER)
    if start:
        space = text.find(" ", start, hit["pos"])
        start = space + 1 if space >= 0 else start
    if end < len(text):
        space = text.rfind(" ", hit["pos"], end)
        end = space if space > 0 else end
    cut = text[start:end].replace("\n", " ")
    return ("… " if start else "") + highlight(cut, hit["patterns"]) + (" …" if end < len(text) else "")


def highlight_page(page: str, patterns: list) -> str:
    """Bold the matched words in a tafsir page that is already HTML (tag lines are left alone)."""
    lines = []
    for line in normalize(page).split("\n"):
        if line.startswith("<"):
            lines.append(line)
        else:
            lines.append(highlight(html.unescape(line), patterns))
    return "\n".join(lines)


def best_page(pages: list, patterns: list) -> int:
    """The page holding most of the searched words."""
    def score(i):
        body = normalize("\n".join(l for l in pages[i].split("\n") if not l.startswith("<")))
        counts = [len(re.findall(p, body)) for p in patterns]
        return (sum(1 for c in counts if c), sum(counts), -i)

    return max(range(len(pages)), key=score)
