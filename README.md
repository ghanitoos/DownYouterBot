# LoadingDown / DownYouterBot

Modern Telegram video downloader bot (aiogram + yt-dlp).

Send a video link — YouTube, Instagram, Facebook, or most other sites
yt-dlp supports — pick a quality (or audio-only with a selectable
bitrate), and watch a live progress card edited in place. The file is
delivered streamable, directly playable in Telegram, with no
forwarded-from header.

## Features

- 🌐 First step asks the user's language: Deutsch, English, فارسی,
  Русский, العربية. All bot messages are localized; `/language`
  changes it any time. The slash command menu is registered in all
  five languages.
- 🎬 YouTube (cookie-free via a PO Token provider), Instagram,
  Facebook, and generic web links. Private/login-walled content
  returns a friendly localized error.
- ⬇️ Quality buttons with readable labels (e.g. `720p • HD`) and
  approximate sizes, plus 🎵 audio-only at 64/128/192/320 kbps.
- 📊 Live download/upload progress in a single edited message.
- 🗄️ No local files are kept: after upload to a randomly picked
  private cache channel (last upload older than a random 5–10
  minutes) the local file is deleted and only Telegram IDs remain.
- 📥 SQLite database (`data/bot.db`): per-user download history with
  date, readable title from metadata, kind, quality and Telegram
  file/channel IDs. `/downloads` lists a user's downloads and
  re-sends any of them from its Telegram ID.
- 🛠️ Admin panel (`/admin`) and a daily limit of 20 downloads per
  user (Europe/Berlin day), configurable in the panel.

## Configuration

Secrets never live in this repository. At runtime the bot reads:

- `BOT_TOKEN` environment variable, or `data/bot_token.txt`
  (mode 600, gitignored).
- Optional Telethon userbot: `data/telethon.env`
  (`TELETHON_API_ID`, `TELETHON_API_HASH`, `DOWN_CHANNEL`) and
  `data/telethon.session`, created once with `login_userbot.py`.
- `data/channels.json`: cache channels the userbot can post to and
  the bot administrates.
- `data/admins.json`: list of admin Telegram user IDs,
  e.g. `[123456789]` (and/or `ADMIN_IDS` env, comma-separated).

`data/`, `cache/`, `.venv/`, session files and the PO Token provider
checkout are all gitignored.

## Run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
BOT_TOKEN=... .venv/bin/python run.py
```

For cookie-free YouTube downloads, build the
[bgutil PO Token provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider)
into `bgutil-provider/` (script mode) and keep
`YOUTUBE_POT_ENABLED=1` (default).
