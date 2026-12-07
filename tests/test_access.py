"""Доступ к командам входа в веб-кабинет."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.bot import access


@pytest.fixture
def allow_only_111(monkeypatch):
    async def fake(tg_id: int) -> bool:
        return tg_id == 111
    monkeypatch.setattr(access, "is_allowed", fake)


async def test_stranger_is_blocked(allow_only_111):
    handler = AsyncMock()
    event = SimpleNamespace(from_user=SimpleNamespace(id=999), answer=AsyncMock())
    assert await access.AccessMiddleware()(handler, event, {}) is None
    handler.assert_not_called()


async def test_operator_passes(allow_only_111):
    handler = AsyncMock(return_value="ok")
    event = SimpleNamespace(from_user=SimpleNamespace(id=111), answer=AsyncMock())
    assert await access.AccessMiddleware()(handler, event, {}) == "ok"
    handler.assert_awaited_once()


async def test_bot_is_only_for_private_sign_in(allow_only_111, monkeypatch):
    from contextlib import asynccontextmanager
    from datetime import datetime, timezone

    from aiogram import Bot
    from aiogram.dispatcher.event.bases import UNHANDLED
    from aiogram.types import Chat, Message, Update, User

    from app.bot import runner
    from app.web.auth import Auth

    auth = Auth()
    signed_in = auth.open_session(111)
    dispatcher = runner.build_dispatcher(auth)
    session = SimpleNamespace(commit=AsyncMock())

    @asynccontextmanager
    async def factory():
        yield session

    issue = AsyncMock(return_value="dr_personal-test-key")
    monkeypatch.setattr(runner, "async_session_factory", factory)
    monkeypatch.setattr(runner, "issue_key", issue)
    record_messages = AsyncMock()
    monkeypatch.setattr(runner, "record_messages", record_messages)
    answer = AsyncMock(return_value=SimpleNamespace(message_id=2))
    monkeypatch.setattr(Message, "answer", answer)

    def update(text, employee_id=111, chat_type="private"):
        return Update(update_id=1, message=Message(
            message_id=1, date=datetime.now(timezone.utc), text=text,
            chat=Chat(id=employee_id, type=chat_type),
            from_user=User(id=employee_id, is_bot=False, first_name="Оператор"),
        ))

    assert dispatcher.resolve_used_update_types() == ["message"]
    async with Bot("111:fake-token").context() as bot:
        for old_command in ("/menu", "/version", "/pay", "/tasks"):
            assert await dispatcher.feed_update(bot, update(old_command)) is UNHANDLED
        assert await dispatcher.feed_update(bot, update("/webkey", chat_type="group")) is UNHANDLED
        answer.assert_not_called()

        await dispatcher.feed_update(bot, update("/start"))
        answer.assert_awaited_once()
        assert "/webkey" in answer.await_args.args[0]
        issue.assert_not_called()
        answer.reset_mock()

        await runner.build_dispatcher(None).feed_update(bot, update("/webkey"))
        answer.assert_awaited_once_with("Кабинет сейчас недоступен.")
        issue.assert_not_called()
        answer.reset_mock()

        await dispatcher.feed_update(bot, update("/webkey", employee_id=999))
        issue.assert_not_called()
        answer.assert_awaited_once_with(access.DENIED_TEXT)

        answer.reset_mock()
        await dispatcher.feed_update(bot, update("/webkey"))
        issue.assert_awaited_once_with(session, 111)
        session.commit.assert_awaited_once()
        assert auth.user(signed_in) is None
        record_messages.assert_awaited_once_with(session, "dr_personal-test-key", 111, 1, 2)
        answer.assert_awaited_once()
        assert "dr_personal-test-key" in answer.await_args.args[0]
