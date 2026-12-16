"""Первичная инициализация: арендодатель + владельцы-операторы + настройки.

Запуск один раз после первого деплоя:
    python -m app.scripts.bootstrap

Идемпотентно: повторный запуск не создаёт дубли. Реквизиты арендодателя
и параметры потом правятся в кабинете.
"""
from __future__ import annotations

import asyncio
import os

from sqlalchemy import func, select

from app.config import get_settings
from app.db.base import async_session_factory
from app.db.enums import OrgType, TaxMode, UserRole
from app.db.models import Landlord, User
from app.services import karta_service, settings_service
from app.utils.logger import logger


async def bootstrap() -> None:
    settings = get_settings()
    async with async_session_factory() as session:
        await session.execute(select(func.pg_advisory_xact_lock(72401, 2)))
        landlord = (await session.execute(select(Landlord).order_by(Landlord.id).limit(1))).scalar_one_or_none()
        if landlord is None:
            landlord = Landlord(
                name=os.environ.get("LANDLORD_NAME", "Мой бизнес"),
                type=OrgType.ip,
                inn=os.environ.get("LANDLORD_INN", "000000000000"),
                tax_mode=TaxMode.ausn,
            )
            session.add(landlord)
            await session.flush()
            logger.info("Создан арендодатель id=%s", landlord.id)
        else:
            logger.info("Арендодатель уже существует id=%s", landlord.id)

        await karta_service.initialize_map_registry(session, landlord.id)
        await settings_service.ensure_defaults(session, landlord.id)

        for tg_id in settings.admin_ids:
            exists = (await session.execute(select(User).where(User.tg_id == tg_id))).scalar_one_or_none()
            if exists is None:
                session.add(User(landlord_id=landlord.id, tg_id=tg_id, role=UserRole.owner, name="Владелец"))
                logger.info("Добавлен владелец")

        await session.commit()
    logger.info("Инициализация завершена. Реквизиты и настройки правьте в кабинете.")


if __name__ == "__main__":
    asyncio.run(bootstrap())
