"""Базовый класс моделей, асинхронный движок и фабрика сессий."""
from __future__ import annotations


from sqlalchemy.ext.asyncio import (
    AsyncAttrs,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(AsyncAttrs, DeclarativeBase):
    """Общий декларативный базовый класс для всех моделей."""


_settings = get_settings()

engine = create_async_engine(
    _settings.sqlalchemy_dsn,
    pool_pre_ping=True,
    pool_timeout=10,
    hide_parameters=True,
    connect_args={"command_timeout": 60, "server_settings": {"lock_timeout": "10s", "idle_in_transaction_session_timeout": "120s"}},
)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)
