"""Compose health probe for installations with and without HTTP."""
import asyncio
from urllib.request import urlopen

from sqlalchemy import text

from app.config import get_settings
from app.db.base import engine


async def check_db():
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM web_sessions LIMIT 1"))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    settings = get_settings()
    if settings.web_enabled:
        with urlopen(f"http://127.0.0.1:{settings.karta_port}/ready", timeout=5) as response:
            if response.status != 200:
                raise SystemExit(1)
    else:
        asyncio.run(check_db())
