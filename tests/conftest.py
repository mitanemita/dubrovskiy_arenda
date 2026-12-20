"""PostgreSQL fixtures with a separate schema for each integration test."""
import os
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Configure app imports without inheriting a production DATABASE_URL.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
os.environ["APP_ENV"] = "test"
os.environ["ALLOW_TEST_RESET"] = "true"
os.environ["DATABASE_URL"] = TEST_DATABASE_URL or "postgresql+asyncpg://localhost/arenda_test"

from app.db.base import Base
from app.db import models  # noqa: F401  (registers models in metadata)

ROOT = Path(__file__).resolve().parents[1]


@pytest_asyncio.fixture
async def postgres_engine():
    if not TEST_DATABASE_URL or make_url(TEST_DATABASE_URL).drivername != "postgresql+asyncpg":
        pytest.fail("Set TEST_DATABASE_URL to a PostgreSQL test database (postgresql+asyncpg).")
    schema = f"test_{uuid4().hex}"
    admin_engine = create_async_engine(TEST_DATABASE_URL)
    try:
        async with admin_engine.begin() as conn:
            await conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
        engine = create_async_engine(
            TEST_DATABASE_URL, connect_args={"server_settings": {"search_path": schema, "timezone": "UTC"}},
        )
        try:
            yield engine
        finally:
            await engine.dispose()
            async with admin_engine.begin() as conn:
                await conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
    finally:
        await admin_engine.dispose()


@pytest_asyncio.fixture
async def migrate(postgres_engine):
    async def run(direction, revision):
        def apply(connection):
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("script_location", str(ROOT / "alembic"))
            config.attributes["connection"] = connection
            action = {"upgrade": command.upgrade, "downgrade": command.downgrade}[direction]
            action(config, revision)

        async with postgres_engine.begin() as conn:
            await conn.run_sync(apply)

    return run


@pytest_asyncio.fixture
async def session(postgres_engine) -> AsyncSession:
    """Create model tables in the test's PostgreSQL schema."""
    async with postgres_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(postgres_engine, expire_on_commit=False)
    async with factory() as session:
        yield session
