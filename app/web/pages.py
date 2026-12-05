"""HTML для рабочего кабинета."""
import re
from html import escape

from aiohttp import web


def alphabetical(value):
    """Case-insensitive order with room numbers sorted naturally."""
    text = str(value or "").casefold().replace("ё", "е")
    return tuple(int(part) if index % 2 else part
                 for index, part in enumerate(re.split(r"([0-9]+)", text)))


def e(value) -> str:
    return escape(str(value if value is not None else ""), quote=True)


def page(title: str, body: str, *, signed_in: bool = False, status: int = 200) -> web.Response:
    links = (
        ("/app/", "Обзор", "home"), ("/app/tasks", "Задачи", "tasks"),
        ("/app/finance/contracts", "Оплаты", "payments"), ("/app/finance", "Учёт и отчёты", "finance"),
        ("/app/directory", "Справочники", "directory"), ("/app/map", "Карта", "map"),
        ("/app/settings", "Настройки", "settings"),
    )
    brand = '<a class="brand" href="/app/"><img src="/app/assets/icon-192.png" width="38" height="38" alt=""><span>Дубровский<small>Аренда</small></span></a>'
    icons = {
        "home": "M3 9 12 3l9 6v11H3Z M9 20v-6h6v6",
        "tasks": "M5 4h14v16H5Z M8 9l2 2 4-4 M8 15h8",
        "payments": "M3 6h18v12H3Z M3 10h18 M6 15h4",
        "finance": "M4 20h16 M6 17v-6 M12 17V5 M18 17V8",
        "directory": "M3 7h7l2 2h9v10H3Z",
        "map": "M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3Z M9 3v15 M15 6v15",
        "settings": "M4 7h16 M4 17h16 M8 4v6 M16 14v6",
    }
    compact_name = {"directory": "База", "finance": "Учёт"}
    nav = "".join(
        f'<a href="{href}" data-section="{icon}" aria-label="{label}">'
        f'<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        f'<path d="{icons[icon]}"/></svg><span class="nav-full">{label}</span>'
        f'<span class="nav-compact" aria-hidden="true">{compact_name.get(icon, label)}</span></a>'
        for href, label, icon in links
    )
    logout = '<form method="post" action="/app/logout"><button class="quiet">Выйти</button></form>'
    more = ('<details class="mobile-menu"><summary>Ещё</summary><div class="mobile-menu-panel">'
            '<a href="/app/finance">Учёт и отчёты</a><a href="/app/settings">Настройки</a>'
            f'{logout}</div></details>')
    sidebar = (f'<aside class="sidebar">{brand}<nav aria-label="Разделы">{nav}</nav>{more}'
               f'<div class="desktop-logout">{logout}</div></aside>'
               if signed_in else f'<header class="public-header">{brand}</header>')
    install_open = "" if signed_in else "open"
    return web.Response(status=status, content_type="text/html", text=f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{e(title)} · Дубровский Аренда</title><meta name="theme-color" content="#153a32">
<link rel="manifest" href="/app/manifest.webmanifest"><link rel="apple-touch-icon" href="/app/assets/icon-192.png">
<link rel="stylesheet" href="/app/assets/app.css"><script defer src="/app/assets/app.js"></script></head>
<body class="{'workspace' if signed_in else 'public'}">{sidebar}
<main id="main-content"><div id="action-feedback" role="status" hidden></div>{body}
<details class="install" id="install" {install_open}><summary>Добавить на главный экран</summary>
<div class="install-grid"><p><strong>iPhone и iPad</strong><br>В Safari нажмите «Поделиться», затем «На экран Домой» и «Добавить».</p>
<p><strong>Android</strong><br>Откройте меню Chrome и выберите «Добавить на главный экран» или «Установить приложение».</p>
<p><strong>Компьютер</strong><br>В Chrome или Edge нажмите значок установки в адресной строке, если он доступен.</p></div>
<button id="install-button" type="button" hidden>Установить приложение</button></details>
</main></body></html>""")


def login(error="", *, key_url=""):
    note = f'<p class="notice" role="alert">{e(error)}</p>' if error else ""
    help_link = (f'<a href="{e(key_url)}" target="_blank" rel="noopener noreferrer">Открыть бота</a>'
                 if key_url else "")
    return page("Вход", f"""<section class="signin panel">
<h1>Вход в кабинет</h1>
<p>Введите личный ключ, выданный командой <code>/webkey</code>.</p>
{note}<form method="post" action="/app/login">
<label>Ключ доступа<input name="access_key" type="password" maxlength="46"
autocomplete="current-password" spellcheck="false" required></label>
<button>Войти</button></form>{help_link}</section>""")
