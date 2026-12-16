"""Reject stale edits after locking and reloading the target row."""
from aiohttp import web

from app.web.pages import e


def version(obj):
    return obj.updated_at.isoformat() if obj is not None else ""


def field(value):
    return f'<input type="hidden" name="revision" value="{e(value)}">'


def verify(data, current, path):
    if data.get("revision") != current:
        raise web.HTTPConflict(content_type="text/html", text=(
            '<!doctype html><meta charset="utf-8"><main><p role="alert">'
            'Запись изменилась. Обновите страницу и повторите изменение.</p>'
            f'<a href="{e(path)}">Открыть актуальную карточку</a></main>'
        ))
