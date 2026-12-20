"""Определение арендодателя (система однопользовательская: один арендодатель)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Landlord


async def get_default_landlord_id(session: AsyncSession) -> int | None:
    """ID единственного арендодателя."""
    owners = (await session.scalars(select(Landlord.id).limit(2))).all()
    return owners[0] if len(owners) == 1 else None
