import asyncio
import sys
from pathlib import Path
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from loguru import logger

# add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.config import settings
from src.bot.handlers import yt, admin

logger.remove()
logger.add(sys.stderr, level="INFO")

# Log cookie configuration for debugging
if getattr(settings, 'youtube_cookies_file', None):
    logger.info(f"YouTube cookies configured: {settings.youtube_cookies_file} (exists={Path(settings.youtube_cookies_file).exists()})")
else:
    logger.info("YouTube cookies not configured (downloads of restricted videos may fail)")

async def main():
    if not settings.bot_token:
        logger.error("توکن ربات تنظیم نشده است در config/secrets/bot_token.secret")
        return

    bot = Bot(token=settings.bot_token)
    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)

    dp.include_router(admin.router)
    dp.include_router(yt.router)

    bot_info = await bot.get_me()
    logger.info(f"Bot running: @{bot_info.username}")

    await dp.start_polling(bot)

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Stopped")
