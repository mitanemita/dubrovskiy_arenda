"""HTML для рабочего кабинета."""
from html import escape

from aiohttp import web


def e(value) -> str:
    return escape(str(value if value is not None else ""), quote=True)


def page(title: str, body: str, *, signed_in: bool = False, status: int = 200) -> web.Response:
    nav = """
      <nav aria-label="Разделы"><a href="/app/">Обзор</a><a href="/app/tasks">Задачи</a>
      <a href="/app/finance">Финансы</a><a href="/app/directory">Справочники</a>
      <a href="/app/map">Карта</a><a href="/app/settings">Настройки</a></nav>
      <form method="post" action="/app/logout"><button class="quiet">Выйти</button></form>
    """ if signed_in else ""
    return web.Response(status=status, content_type="text/html", text=f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} · Дубровский Аренда</title><meta name="theme-color" content="#153a32">
<link rel="manifest" href="/app/manifest.webmanifest"><link rel="apple-touch-icon" href="/app/assets/icon-192.png">
<link rel="stylesheet" href="/app/assets/app.css"><script defer src="/app/assets/app.js"></script></head>
<body><header><a class="brand" href="/app/"><img src="/app/assets/icon-192.png" width="36" height="36" alt="">Дубровский <span>Аренда</span></a>{nav}</header>
<main>{body}
<details class="install" id="install" open><summary>Добавить на главный экран</summary>
<div class="install-grid"><p><strong>iPhone и iPad</strong><br>В Safari нажмите «Поделиться», затем «На экран Домой» и «Добавить».</p>
<p><strong>Android</strong><br>Откройте меню Chrome и выберите «Добавить на главный экран» или «Установить приложение».</p>
<p><strong>Компьютер</strong><br>В Chrome или Edge нажмите значок установки в адресной строке, если он доступен.</p></div>
<button id="install-button" type="button" hidden>Установить приложение</button></details>
</main></body></html>""")


def login(error="", *, url=""):
    note = f'<p class="notice" role="alert">{e(error)}</p>' if error else ""
    form = f"""<p>Получите одноразовый код в службе подтверждения и введите его здесь.</p>
<a class="button" href="{e(url)}" target="_blank" rel="noopener noreferrer">Получить код</a>
<form method="post" action="/app/confirm"><label>Одноразовый код<input name="code" inputmode="numeric" pattern="[0-9]{{6}}" autocomplete="one-time-code" required></label><button>Войти</button></form>
<a href="/app/login">Начать заново</a>""" if url else """
<p>Получите личный ключ командой <code>/webkey</code> в службе подтверждения.</p>
<form method="post" action="/app/login"><label>Ключ доступа<input name="access_key" type="password" maxlength="46" autocomplete="current-password" spellcheck="false" required></label>
<button>Продолжить</button></form>"""
    return page("Вход", f'<section class="signin panel"><h1>Вход в кабинет</h1>{note}{form}</section>')
