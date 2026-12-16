"""Typed aiohttp request keys shared by cabinet handlers."""
from collections.abc import Callable

from aiohttp import web
from sqlalchemy.ext.asyncio import AsyncSession

db = web.RequestKey("db", AsyncSession)
is_admin = web.RequestKey("is_admin", bool)
landlord = web.RequestKey("landlord", int)
operator_id = web.RequestKey[int | None]("operator_id")
new_submission = web.RequestKey[Callable[..., str]]("new_submission")
valid_submission = web.RequestKey[Callable[[str], bool]]("valid_submission")
take_submission = web.RequestKey[Callable[[str], bool]]("take_submission")
