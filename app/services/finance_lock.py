"""Acquire the lease before its payments and charges, even with autoflush disabled."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Lease


async def lock_lease(session: AsyncSession, lease_id: int) -> Lease:
    await session.flush()
    return (
        await session.scalars(
            select(Lease)
            .where(Lease.id == lease_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).one()
