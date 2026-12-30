# LoadingDown / DownYouterBot

Modern Telegram video downloader bot (aiogram + yt-dlp).

Send a video link — YouTube, Instagram, Facebook, or most other sites
yt-dlp supports — pick a quality, and watch a live progress message
(percent bar, size, speed, ETA, upload percent) edited in place.
The video is delivered streamable, directly playable in Telegram,
with no forwarded-from header.

## Features

- 🌐 First step asks the user's language: Deutsch, English, فارسی,
  Русский, العربية. All bot messages are localized; `/language`
  changes it any time.
- 🎬 YouTube (cookie-free via a PO Token provider), Instagram,
  Facebook, and generic web links. Private/login-walled content
  returns a friendly localized error.
- ⬇️ Quality buttons with readable labels (e.g. `720p • HD`) and
  approximate sizes; only actually available qualities are shown.
- 📊 Live download/upload progress in a single edited message.
- 🗄️ Cache: with the optional Telethon userbot configured, files are
  uploaded once to a randomly picked private cache channel
  (`data/channels.json`; the channel's last upload must be older than
  a random 5–10 minutes) and copied to users with `copy_message`, so
  large files (up to ~2 GB) work and repeat requests are instant.
- 🔁 "Download another quality" button after delivery.

## Configuration

Secrets never live in this repository. At runtime the bot reads:

- `BOT_TOKEN` environment variable, or `data/bot_token.txt`
  (mode 600, gitignored).
- Optional Telethon userbot: `data/telethon.env`
  (`TELETHON_API_ID`, `TELETHON_API_HASH`, `DOWN_CHANNEL`) and
  `data/telethon.session`, created once with `login_userbot.py`.
- `data/channels.json`: cache channels the userbot can post to and
  the bot administrates.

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
