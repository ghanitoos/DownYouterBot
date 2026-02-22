# DownYouterBot

این پرونده شامل راهنمایی‌های سریع به زبان انگلیسی و فارسی است. این ریپازیتوری عمومی است — هیچ‌گونه راز، فایل سشن یا کلید خصوصی را commit نکنید.

Quick Start (English)

1. Create and activate a virtual environment and install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. Keep secrets outside the repository:

- Put trigger-time secrets (bot token, Telethon API ID/HASH) into an environment file loaded by systemd or CI. Do not commit `.env`.
- Store Telethon session files and cookies under `config/secrets/` (this path is ignored by `.gitignore`).

3. Start the service (systemd):

```bash
sudo systemctl daemon-reload
sudo systemctl enable downyouter-bot.service
sudo systemctl start downyouter-bot.service
sudo journalctl -u downyouter-bot.service -f
```

Deploy key (recommended)

Create a secure key file outside the repo (e.g. `~/.ssh/downyouter_deploy_key`) and add the public key to GitHub as a deploy key.

Notes on public repositories

- The provided `.gitignore` excludes environment files, session files, cookies, logs and database files. Verify before committing.
- If a secret was accidentally committed, remove it from the history before pushing.

--

راهنمای سریع (فارسی)

DownYouter — یک ربات دانلود یوتیوب به تلگرام است که از منطق دانلود `javidnaman_bot` استفاده می‌کند و می‌تواند فایل‌های بزرگ را از طریق یک userbot آپلود کند.

راه‌اندازی سریع:

1. ساخت virtualenv و نصب وابستگی‌ها:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. قرار دادن اسرار خارج از ریپو:

- توکن بات و شناسه/هش Telethon را در `.env` یا فایل محیطی که systemd می‌خواند قرار دهید؛ این فایل را commit نکنید.
- فایل‌های session و کوکی‌ها را در `config/secrets/` نگهداری کنید و از commit آن‌ها خودداری کنید.

3. اجرای سرویس با systemd:

```bash
sudo systemctl daemon-reload
sudo systemctl enable downyouter-bot.service
sudo systemctl start downyouter-bot.service
sudo journalctl -u downyouter-bot.service -f
```

فایل‌هایی که نباید در ریپازیتوری عمومی قرار گیرند:

- `.env`, `config/secrets/*`, `*.session`, `cookies.txt`, فایل‌های لاگ، پایگاه‌های داده، کلیدهای خصوصی.

اگر مایلید، من می‌توانم به‌صورت ایمن اولین push را برایتان انجام دهم. در این صورت، تایید کنید که می‌خواهید من از توکن ارائه‌شده برای push استفاده کنم.
