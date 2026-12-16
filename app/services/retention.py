"""Bounded removal of expired credentials and non-bank replay markers only."""
from datetime import timedelta

from sqlalchemy import delete, func, or_, select

from app.db.models import FinanceSubmission, WebAccessKey, WebSession


async def cleanup(db):
    stats = {}
    for table, pk, expired in (
        (WebSession, WebSession.employee_id, WebSession.expires_at <= func.now()),
        (WebAccessKey, WebAccessKey.employee_id,
         or_(WebAccessKey.expires_at.is_(None), WebAccessKey.expires_at <= func.now())),
        (FinanceSubmission, FinanceSubmission.token,
         (FinanceSubmission.external_digest.is_(None)) &
         (FinanceSubmission.created_at < func.now() - timedelta(days=90))),
    ):
        candidates = select(pk).where(expired).limit(1000).with_for_update(skip_locked=True)
        result = await db.execute(delete(table).where(pk.in_(candidates)).execution_options(synchronize_session=False))
        stats[table.__tablename__] = result.rowcount
    return stats
