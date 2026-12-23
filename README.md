# Quran Malayalam Bot 🌙

A Telegram bot that serves Quranic verse meanings in Malayalam.

## Features

- Look up any verse by sending `surah:verse` — example: `1:1` or `2:255`
- Inline mode — use in any chat by typing `@YourBotUsername 2:255`
- Language toggle — choose Malayalam only, Arabic only, or both
- Qira'at mode with verse-by-verse audio (/qiraat)
- **Amani Moulavi tafsir** — every verse comes with two buttons:
  - 📖 വാക്കർത്ഥം — word-by-word meaning of the verse
  - 📚 വ്യാഖ്യാനം — interpretation of the passage the verse belongs to, with footnotes, in pages
- The interpretation button can be switched off in /settings (it is ON by default)
- **Topic search** — send a word or phrase instead of a verse number (in groups use `/search`).
  It runs inside the bot, with no external API. It looks in the topic index `data/topics.txt`
  and in the translation and tafsir text, and shows the matching lines with the words in bold.
  The topic index can be edited by hand; each line is `title | other wordings | verses | check words`.

## Commands

| Command | Description |
|---|---|
| /start | Welcome message and instructions |
| /help | How to use the bot |
| /settings | Language, reciter, and interpretation ON/OFF |
| /qiraat | Qira'at mode with audio |
| /search | Search by topic or words, e.g. `/search നോമ്പ്` |

## Setup

### Environment Variables

| Variable | Description |
|---|---|
| BOT_TOKEN | Your Telegram bot token from BotFather |
| ADMIN_IDS | Comma-separated Telegram user IDs allowed to use /stats, /broadcast, /backup |
| AMANI_KEY | Secret key that opens `data/amani.enc` (Amani tafsir). Never commit it. |

### Running Locally

```bash
pip install -r requirements.txt
cp .env.example .env
# Edit .env and add your BOT_TOKEN
python main.py
```

### Deploying to Railway

1. Push this repo to GitHub
2. Create a new project on Railway and connect the GitHub repo
3. Add BOT_TOKEN and AMANI_KEY as environment variables in the Railway dashboard (Variables)
4. Railway will deploy automatically

## Data Files

- `quran.json` — Malayalam translation of the Quran (114 Surahs, 6236 verses)
- Arabic JSON will be added in a future update

## Adding Arabic Support Later

When the Arabic JSON file is ready, it will be loaded alongside `quran.json`
and the language toggle will become fully functional for Arabic and both modes.

## License

The code is under the [MIT License](LICENSE). The Quran text, the Malayalam translation and the tafsir in `arabic.json`, `quran.json` and `data/amani/` belong to their original publishers and are not covered by that licence.- `data/amani.enc` — Amani Moulavi's tafsir (വിശുദ്ധ ഖുർആൻ വിവരണം), **encrypted**.
  The tafsir is copyrighted and used with the publishers' permission, so only an
  encrypted copy is kept here. The bot opens it in memory with the secret key in the
  `AMANI_KEY` environment variable; without the key the tafsir buttons are simply hidden.
  Inside is one JSON file per surah: interpretation sections with footnotes,
  word-by-word meanings and the surah introduction. The original Word files used old
  ASCII fonts (ML-TT for Malayalam, AXtSalwa for Arabic); the text was converted to
  Unicode, and verses were renumbered to the standard numbering where that edition
  differs (surahs 5 and 26).
- `tools/pack_amani.py` — re-creates `data/amani.enc` from the plain JSON files
  (kept outside this repository) with the same key.

## License

The code is under the [MIT License](LICENSE). The Quran text, the Malayalam translation and the tafsir in `arabic.json`, `quran.json` and `data/amani/` belong to their original publishers and are not covered by that licence.
