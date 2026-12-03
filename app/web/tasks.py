"""Страницы и формы задач."""
from datetime import date

from aiohttp import web
from sqlalchemy import select

from app.db.enums import TaskPriority, TaskStatus
from app.db.models import Notification, Task
from app.services import task_service
from app.web.finance import today
from app.web.pages import e, page

PRIORITIES = {TaskPriority.high: "Высокий", TaskPriority.medium: "Обычный", TaskPriority.low: "Низкий"}


def task_form(task=None):
    priority = task.priority if task else TaskPriority.medium
    options = "".join(
        f'<option value="{key.value}" {"selected" if key == priority else ""}>{name}</option>'
        for key, name in PRIORITIES.items()
    )
    action = f"/app/tasks/{task.id}" if task else "/app/tasks"
    return f"""<form method="post" action="{action}">
<label>Название<input name="title" value="{e(task.title if task else '')}" required maxlength="500"></label>
<label>Описание<textarea name="description" rows="3" maxlength="4000">{e(task.description if task else '')}</textarea></label>
<div class="grid"><label>Исполнитель<input name="assignee" value="{e(task.assignee if task else '')}" maxlength="64"></label>
<label>Приоритет<select name="priority">{options}</select></label>
<label>Срок<input type="date" name="due_date" value="{e(task.due_date if task else '')}"></label></div>
<button>Сохранить задачу</button></form>"""


def render_tasks(items, *, done: bool, unread: int):
    heading = "Выполнена" if done else "Срок"
    rows = "".join(
        f"""<tr><td><a href="/app/tasks/{task.id}">{e(task.title)}</a></td><td>{e(task.assignee or "Общая")}</td>
        <td>{PRIORITIES[task.priority]}</td><td>{e(task_date(task, done))}</td></tr>"""
        for task in items
    )
    table = (
        '<div class="table-wrap"><table><thead><tr><th>Задача</th><th>Исполнитель</th><th>Приоритет</th>'
        f'<th>{heading}</th>'
        f'</tr></thead><tbody>{rows}</tbody></table></div>' if rows else '<p class="muted">Здесь пока нет задач.</p>'
    )
    create = "" if done else f'''<details class="panel"><summary>Новая задача</summary>{task_form()}</details>
<details class="panel"><summary>Добавить список задач</summary><form method="post" action="/app/tasks/bulk">
<label>По одной задаче на строку<textarea name="lines" rows="6" maxlength="12000" required></textarea></label>
<p>В конце строки можно указать приоритет 1–3 или срок в формате ДД.ММ.ГГГГ.</p>
<button>Добавить задачи</button></form></details>'''
    return page("Задачи", f"""
<div class="section-head"><h1>Задачи</h1><a href="/app/tasks/inbox">Напоминания ({unread})</a></div>
<div class="stack"><div><a href="/app/tasks">В работе</a> · <a href="/app/tasks?view=done">Выполненные</a></div>
{create}<section class="panel">{table}</section></div>""", signed_in=True)


async def index(request):
    db, landlord = request["db"], request["landlord"]
    done = request.query.get("view") == "done"
    items = await (task_service.list_done_tasks(db, landlord) if done else task_service.list_tasks(db, landlord))
    unread = await task_service.count_task_notifications(db, landlord)
    return render_tasks(items, done=done, unread=unread)


async def inbox(request):
    rows = await task_service.list_task_notifications(request["db"], request["landlord"])
    items = "".join(
        f'''<article class="panel"><h2>{e(row.subject)}</h2><p>{e(row.body)}</p>
<form method="post" action="/app/tasks/inbox/{row.id}"><button>Открыть и отметить прочитанным</button></form></article>'''
        for row in rows
    )
    return page("Напоминания", f"""
<div class="section-head"><h1>Напоминания</h1><a href="/app/tasks">Все задачи</a></div>
<div class="stack">{items or '<p>Новых напоминаний нет.</p>'}
<form action="/app/tasks/inbox" method="post"><button>Отметить прочитанными</button></form></div>""", signed_in=True)


async def read_inbox(request):
    await task_service.mark_all_task_notifications_read(request["db"], request["landlord"])
    await request["db"].commit()
    return web.HTTPSeeOther("/app/tasks/inbox")


async def load_task(request, *, lock=False):
    query = select(Task).where(Task.id == int(request.match_info["id"]), Task.landlord_id == request["landlord"])
    task = await request["db"].scalar(query.with_for_update() if lock else query)
    if task is None:
        raise web.HTTPNotFound()
    return task


async def detail(request):
    task = await load_task(request)
    finish = f'<button name="action" value="done">Завершить</button>' if task.status == TaskStatus.open else ''
    return page("Задача", f"""
<div class="section-head"><h1>{e(task.title)}</h1><a href="/app/tasks">Все задачи</a></div>
<div class="stack"><section class="panel">{task_form(task)}</section>
<section class="panel"><form method="post" action="/app/tasks/{task.id}/action">{finish}
<details><summary>Удаление задачи</summary><p>Задача будет удалена из кабинета.</p>
<button name="action" value="delete">Подтвердить удаление</button></details></form></section></div>""", signed_in=True)


async def save(request):
    data = await request.post()
    title = str(data.get("title", "")).strip()
    description = str(data.get("description", "")).strip() or None
    assignee = str(data.get("assignee", "")).strip() or None
    task = await load_task(request, lock=True) if "id" in request.match_info else None
    try:
        if not title or len(title) > 500 or len(description or "") > 4000 or len(assignee or "") > 64:
            raise ValueError
        priority = TaskPriority(data.get("priority"))
        due = date.fromisoformat(data["due_date"]) if data.get("due_date") else None
    except (TypeError, ValueError):
        return page("Проверьте задачу", '<h1>Проверьте поля задачи</h1><a href="/app/tasks">К задачам</a>',
                    signed_in=True, status=422)
    db = request["db"]
    if task:
        original_due = task.due_date
        priority_changed = priority != task.priority
        await task_service.update_task(db, task.id, title=title, priority=priority, assignee=assignee, today=today())
        task.description = description
        if due is not None and task.due_date != due and (not priority_changed or due != original_due):
            await task_service.set_due_date(db, task.id, due)
    else:
        user_id = request["operator_id"]
        await task_service.create_task(db, landlord_id=request["landlord"], title=title, priority=priority,
                                       description=description, assignee=assignee, due_date=due, created_by_id=user_id, today=today())
    await db.commit()
    return web.HTTPSeeOther("/app/tasks")


async def action(request):
    task = await load_task(request, lock=True)
    data = await request.post()
    db = request["db"]
    if data.get("action") == "done":
        await task_service.mark_done(db, task.id)
        await task_service.mark_task_notifications_read(db, task.id)
    elif data.get("action") == "delete":
        await task_service.delete_task(db, task.id)
    else:
        raise web.HTTPBadRequest()
    await db.commit()
    return web.HTTPSeeOther("/app/tasks")


def task_date(task, done):
    if done:
        finished = task.completed_at or task.updated_at
        return finished.strftime("%d.%m.%Y") if finished else "—"
    if not task.due_date:
        return "—"
    days = (task.due_date - today()).days
    return f"{task.due_date:%d.%m.%Y}" + (" · просрочена" if days < 0 else " · сегодня" if days == 0 else "")


async def bulk(request):
    data = await request.post()
    lines = str(data.get("lines", "")).splitlines()
    parsed = [task_service.parse_task_line(line) for line in lines]
    tasks = [item for item in parsed if item]
    if not tasks or len(tasks) > 100 or any(len(item[0]) > 500 for item in tasks):
        return page("Проверьте задачи", '<h1>Проверьте список задач</h1><p>До 100 задач по 500 символов.</p>'
                    '<a href="/app/tasks">К задачам</a>', signed_in=True, status=422)
    db = request["db"]
    await task_service.create_tasks_from_lines(db, landlord_id=request["landlord"], lines=lines,
                                               created_by_id=request["operator_id"], today=today())
    await db.commit()
    return web.HTTPSeeOther("/app/tasks")


async def read_one(request):
    db = request["db"]
    row = await db.scalar(select(Notification).where(
        Notification.landlord_id == request["landlord"],
        Notification.id == int(request.match_info["id"]), Notification.type == task_service.TASK_NOTIF_TYPE,
    ).with_for_update())
    if row is None:
        raise web.HTTPNotFound()
    target = "/app/tasks/inbox"
    if row.related_task_id:
        task_id = await db.scalar(select(Task.id).where(Task.id == row.related_task_id,
                                                        Task.landlord_id == request["landlord"]))
        if task_id:
            target = f"/app/tasks/{task_id}"
    await task_service.mark_notification_read(db, row.id)
    await db.commit()
    return web.HTTPSeeOther(target)
