import asyncio
import os
import sys
import threading
import uvicorn


def _load_local_env():
    """Lokal .env va bot_config.env fayllaridan muhit o'zgaruvchilarini yuklaydi."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    for fname in (".env", "bot_config.env"):
        fpath = os.path.join(base_dir, fname)
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        k, v = line.split("=", 1)
                        k, v = k.strip(), v.strip().strip('"').strip("'")
                        if k and v and k not in os.environ:
                            os.environ[k] = v


_load_local_env()

from api import app as fastapi_app

DEFAULT_BOT_TOKEN = ""
DEFAULT_USER_ID = os.environ.get("TELEGRAM_ALLOWED_USER_ID", "5377564628")


def run_fastapi():
    port = int(os.environ.get("PORT", 8000))
    print(f"FastAPI server port {port} da ishga tushmoqda...")
    uvicorn.run(fastapi_app, host="0.0.0.0", port=port)


def start_bot_process():
    try:
        # Yangi thread uchun asyncio event loop o'rnatish
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        import bot
        print("Telegram bot muvaffaqiyatli ishga tushmoqda...")
        bot.main()
    except Exception as e:
        print(f"Bot ishga tushishda xatolik: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    # 1. Telegram botni alohida thread'da ishga tushiramiz
    bot_thread = threading.Thread(target=start_bot_process, daemon=True)
    bot_thread.start()

    # 2. FastAPI ni asosiy oqimda ishga tushiramiz
    run_fastapi()
