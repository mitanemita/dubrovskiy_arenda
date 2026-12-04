"""Первичная инициализация: арендодатель + владельцы-операторы + настройки.

Запуск один раз после первого деплоя:
    python -m app.scripts.bootstrap

Идемпотентно: повторный запуск не создаёт дубли. Реквизиты арендодателя
и параметры потом правятся через бота.
"""
from __future__ import annotations

import asyncio
import os

from sqlalchemy import select

from app.config import get_settings
from app.db.base import async_session_factory
from app.db.enums import OrgType, TaxMode, UserRole
from app.db.models import Landlord, User
from app.services import karta_service, settings_service, technical_seed
from app.utils.logger import logger


async def bootstrap() -> None:
    settings = get_settings()
    async with async_session_factory() as session:
        landlord = (await session.execute(select(Landlord).limit(1))).scalar_one_or_none()
        if landlord is None:
            landlord = Landlord(
                name=os.environ.get("LANDLORD_NAME", "Мой бизнес"),
                type=OrgType.ip,
                inn=os.environ.get("LANDLORD_INN", "000000000000"),
                tax_mode=TaxMode.ausn,
            )
            session.add(landlord)
            await session.flush()
            logger.info("Создан арендодатель id=%s (%s)", landlord.id, landlord.name)
        else:
            logger.info("Арендодатель уже существует id=%s", landlord.id)

        map_import = await technical_seed.import_once(session, landlord.id)
        if map_import is not None:
            logger.info("Импорт карты: создано %s, привязано %s, требует сверки %s",
                        map_import["created"], map_import["matched"], len(map_import["deferred"]))

        await karta_service.initialize_map_registry(session, landlord.id)
        bindings_repair = await technical_seed.repair_bindings_once(session, landlord.id)
        if bindings_repair is not None:
            await session.flush()
            logger.info("Сверка карты: привязано %s, записей без контура %s, контуров без записи %s",
                        bindings_repair["matched"], len(bindings_repair["unmatched"]),
                        len(bindings_repair["unmatched_contours"]))
        expanded_matches = await technical_seed.repair_expanded_bindings_once(session, landlord.id)
        if expanded_matches:
            logger.info("Сверка расширенных литер: привязано %s записей", expanded_matches)
        await settings_service.ensure_defaults(session, landlord.id)

        for tg_id in settings.admin_ids:
            exists = (await session.execute(select(User).where(User.tg_id == tg_id))).scalar_one_or_none()
            if exists is None:
                session.add(User(landlord_id=landlord.id, tg_id=tg_id, role=UserRole.owner, name="Владелец"))
                logger.info("Добавлен владелец tg_id=%s", tg_id)

        await session.commit()
    logger.info("Инициализация завершена. Реквизиты и настройки правьте через бота.")


if __name__ == "__main__":
    asyncio.run(bootstrap())
