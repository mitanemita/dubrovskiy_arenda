"""Emergency session and pending login key revocation. Never prints credentials."""
import argparse
import asyncio

from sqlalchemy import delete, text

from app.db.base import async_session_factory, engine
from app.db.models import WebAccessKey, WebSession


async def revoke_all(session):
    await session.execute(text("LOCK TABLE web_access_keys, web_sessions IN EXCLUSIVE MODE"))
    for model in (WebAccessKey, WebSession):
        await session.execute(delete(model))


async def main():
    try:
        async with async_session_factory.begin() as db:
            await revoke_all(db)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", required=True)
    parser.parse_args()
    asyncio.run(main())
