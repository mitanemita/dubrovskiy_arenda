<!-- Автор: Дубровский Дмитрий · Telegram: @dmitriydubr -->
<!-- AUTHOR-SIG-ENC:U2FsdGVkX18MGJonXQIc576aoZv9Ebauq64ttqYlg3OcDNFQAI/XYGDJFBr16B3GuyvyR57e7Pz3KZJr1Yp06klTTcNQZV8cmusTzmzJrlTSErNtIaLabgk9n5aOqupq -->

<p align="center">
  <strong>Русский</strong> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <img src="docs/media/cards/hero.jpg" alt="Карта базы, ключи и разнос платежа" width="880">
</p>

<h1 align="center">Дубровский Аренда</h1>

<p align="center">
  <strong>Учёт коммерческой недвижимости и автоматизация расчётов</strong><br>
  Веб-кабинет для помещений, договоров, оплат, карты базы и задач команды.
</p>

<p align="center">
  <a href="https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml?query=branch%3Amain"><img src="https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests · main"></a>
  <img src="https://img.shields.io/badge/Python-3.11-326a9c" alt="Python 3.11">
  <img src="https://img.shields.io/badge/PostgreSQL-16-365d78" alt="PostgreSQL 16">
  <img src="https://img.shields.io/badge/SQLAlchemy-2_async-8b4744" alt="SQLAlchemy 2 async">
  <img src="https://img.shields.io/badge/Docker-Compose-167990" alt="Docker Compose">
</p>

<p align="center">
  <a href="#demo">Демо</a> ·
  <a href="#interactive-map">Карта</a> ·
  <a href="#результаты">Результаты</a><br>
  <a href="#возможности">Возможности</a> ·
  <a href="#архитектура">Архитектура</a> ·
  <a href="#модули">Модули</a><br>
  <a href="#запуск">Запуск</a> ·
  <a href="#бизнес-эффект">Эффект</a> ·
  <a href="#автор">Автор</a>
</p>

> **В разработке** — автоматический приём квитанций об оплате через n8n.

Несколько операторов одного арендодателя ведут объект в одном кабинете. Telegram выдаёт ключ входа. Платёж хранится один раз: распределения связывают его с начислениями, частичная оплата оставляет видимый долг, а нераспределённая сумма попадает в сводку отдельно.

<table>
<tr>
<td align="center" width="50%"><strong>10 000+ м²</strong><br><sub>площадь объекта</sub></td>
<td align="center" width="50%"><strong>45+ помещений</strong><br><sub>30+ договоров</sub></td>
</tr>
<tr>
<td align="center" width="50%"><strong>≈ 35 ч/мес.</strong><br><sub>расчётная экономия</sub></td>
<td align="center" width="50%"><strong>с августа 2026</strong><br><sub>в эксплуатации</sub></td>
</tr>
</table>

<a name="demo"></a>

## Демонстрации

Нажмите на карточку — откроется запись экрана.

<p align="center">
<!-- media:00-project-overview -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><img src="docs/media/cards/00-project-overview.jpg" alt="Смотреть видео «Обзор проекта»" width="220"></a>
<!-- /media:00-project-overview -->
<br><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4">00 · Обзор проекта</a></strong>
</p>

### Кабинет и договоры

<table>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:01-authorization -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><img src="docs/media/cards/01-authorization.jpg" alt="Смотреть видео «Вход через Telegram»" width="112"></a>
<!-- /media:01-authorization -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4">01 · Вход через Telegram</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:02-dashboard -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><img src="docs/media/cards/02-dashboard.jpg" alt="Смотреть видео «Обзор и сроки»" width="112"></a>
<!-- /media:02-dashboard -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4">02 · Обзор и сроки</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:03-premises -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><img src="docs/media/cards/03-premises.jpg" alt="Смотреть видео «Помещения и занятость»" width="112"></a>
<!-- /media:03-premises -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4">03 · Помещения и занятость</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:04-tenants -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><img src="docs/media/cards/04-tenants.jpg" alt="Смотреть видео «Карточка арендатора»" width="112"></a>
<!-- /media:04-tenants -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4">04 · Карточка арендатора</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:05-lease-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><img src="docs/media/cards/05-lease-management.jpg" alt="Смотреть видео «Создание и изменение договора»" width="112"></a>
<!-- /media:05-lease-management -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4">05 · Создание и изменение договора</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:06-lease-lifecycle -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><img src="docs/media/cards/06-lease-lifecycle.jpg" alt="Смотреть видео «Завершение, продление и история»" width="112"></a>
<!-- /media:06-lease-lifecycle -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4">06 · Завершение, продление и история</a></strong></sub>
</td>
</tr>
</table>

### Начисления, платежи и счётчики

<table>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:08-payment-allocation -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><img src="docs/media/cards/08-payment-allocation.jpg" alt="Смотреть видео «Распределение платежа»" width="112"></a>
<!-- /media:08-payment-allocation -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4">08 · Распределение платежа</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:09-partial-payments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><img src="docs/media/cards/09-partial-payments.jpg" alt="Смотреть видео «Частичная оплата и переплата»" width="112"></a>
<!-- /media:09-partial-payments -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4">09 · Частичная оплата и переплата</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:10-payment-idempotency -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><img src="docs/media/cards/10-payment-idempotency.jpg" alt="Смотреть видео «Повторная отправка и банковский ID»" width="112"></a>
<!-- /media:10-payment-idempotency -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4">10 · Повторная отправка и банковский ID</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:11-electricity -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><img src="docs/media/cards/11-electricity.jpg" alt="Смотреть видео «Начисление за электричество»" width="112"></a>
<!-- /media:11-electricity -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4">11 · Начисление за электричество</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:12-meter-readings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><img src="docs/media/cards/12-meter-readings.jpg" alt="Смотреть видео «Счётчики и показания»" width="112"></a>
<!-- /media:12-meter-readings -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4">12 · Счётчики и показания</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:13-electricity-review -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><img src="docs/media/cards/13-electricity-review.jpg" alt="Смотреть видео «Ручная сверка»" width="112"></a>
<!-- /media:13-electricity-review -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4">13 · Ручная сверка</a></strong></sub>
</td>
</tr>
</table>

### Расходы, карта и управление

<table>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:14-expenses -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><img src="docs/media/cards/14-expenses.jpg" alt="Смотреть видео «Расходы»" width="112"></a>
<!-- /media:14-expenses -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4">14 · Расходы</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:15-standalone-receipts -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><img src="docs/media/cards/15-standalone-receipts.jpg" alt="Смотреть видео «Поступления без договора»" width="112"></a>
<!-- /media:15-standalone-receipts -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4">15 · Поступления без договора</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:16-financial-adjustments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><img src="docs/media/cards/16-financial-adjustments.jpg" alt="Смотреть видео «Корректировки и аудит»" width="112"></a>
<!-- /media:16-financial-adjustments -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4">16 · Корректировки и аудит</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:18-interactive-map -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><img src="docs/media/cards/18-interactive-map.jpg" alt="Смотреть видео «Карта недвижимости»" width="112"></a>
<!-- /media:18-interactive-map -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4">18 · Карта недвижимости</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:19-technical-floor-plans -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><img src="docs/media/cards/19-technical-floor-plans.jpg" alt="Смотреть видео «Планы и контуры»" width="112"></a>
<!-- /media:19-technical-floor-plans -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4">19 · Планы и контуры</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:20-task-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><img src="docs/media/cards/20-task-management.jpg" alt="Смотреть видео «Задачи сотрудников»" width="112"></a>
<!-- /media:20-task-management -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4">20 · Задачи сотрудников</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:21-notifications -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><img src="docs/media/cards/21-notifications.jpg" alt="Смотреть видео «Напоминания»" width="112"></a>
<!-- /media:21-notifications -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4">21 · Напоминания</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:22-financial-settings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><img src="docs/media/cards/22-financial-settings.jpg" alt="Смотреть видео «Условия расчёта»" width="112"></a>
<!-- /media:22-financial-settings -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4">22 · Условия расчёта</a></strong></sub>
</td>
</tr>
</table>

<a name="interactive-map"></a>

## Интерактивная карта

На плане базы оператор выбирает комнату и сразу видит её номер, площадь, состояние и коммуникации. Литера собирает комнаты в договорный объект: арендатор и ставка относятся к договору, площадь и состояние — к отдельной комнате. Можно назначить одну литеру нескольким контурам, разделить их снова или снять литеру, оставив комнату на плане.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`server.py`](app/web/server.py)

<a name="demo-18"></a>

### 18 · Карта недвижимости

<p align="left">
<!-- media:18-interactive-map -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><img src="docs/media/cards/18-interactive-map.jpg" alt="Смотреть видео «Карта недвижимости»" width="144"></a>
<!-- /media:18-interactive-map -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><strong>Смотреть видео</strong></a>
</p>

Сопоставьте статус комнаты и аренду по литере. На полном плане видны этажи, выбранная комната и сведения о ней.

[`server.py`](app/web/server.py) · [`karta_service.py`](app/services/karta_service.py) · [`test_karta_report.py`](tests/test_karta_report.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-18)

<a name="demo-19"></a>

### 19 · Планы и контуры

<p align="left">
<!-- media:19-technical-floor-plans -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><img src="docs/media/cards/19-technical-floor-plans.jpg" alt="Смотреть видео «Планы и контуры»" width="144"></a>
<!-- /media:19-technical-floor-plans -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><strong>Смотреть видео</strong></a>
</p>

Откройте комнату на карте, измените её состояние и коммуникации. У соседней комнаты своя карточка. Объедините комнаты одной литерой, разделите их снова или снимите литеру.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-19)


## Результаты

- **Регрессии на PostgreSQL 16.** 205 → 223 → **238 тестов** за два этапа, всего +33
  [Три запуска CI](docs/TESTING.md)

- **Два отчёта, 500 объектов.** **2 007 → 8 SQL-запросов** (−99,6%), 920,61 → 253,07 мс (×3,64) при совпавших итогах
  [Замер первого этапа](docs/PERFORMANCE.md)

- **Целостность данных.** 27 последовательных миграций, 11 проверок финансовых данных
  [Схема](docs/DATABASE.md) · [Проверки](app/scripts/check_finances.py)

- **Сборка и качество.** **3 из 3** заданий прошли, включая сборку Docker и проверку UID
  [CI для `174afa9`](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277)

Значок CI отслеживает `main`. Цифры зафиксированы для указанной ревизии и предыдущих контрольных точек. Восстановление копии проверялось на синтетической базе.

### Производительность и оптимизация SQL

Сервис получает начисления сразу по группе договоров, а расход и оплату агрегирует отдельно по помещениям. Во **второй серии**, на временной PostgreSQL с `fsync=off`, пара вызовов заняла 795,67 мс для 500 договоров и 2 136,64 мс для 5 000. В обоих случаях выполнено 8 запросов. Это одиночные замеры без конкурентной нагрузки. [Методика и команды](docs/PERFORMANCE.md) · [Тест бюджета запросов](tests/test_report_load.py)

<a name="demo-00"></a>

### 00 · Обзор проекта

<p align="left">
<!-- media:00-project-overview -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><img src="docs/media/cards/00-project-overview.jpg" alt="Смотреть видео «Обзор проекта»" width="144"></a>
<!-- /media:00-project-overview -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><strong>Смотреть видео</strong></a>
</p>

Проследите путь от помещения до месячного отчёта. Веб-кабинет связывает договор, начисление, распределённый платёж и остаток долга.

[`server.py`](app/web/server.py) · [`report_service.py`](app/services/report_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-00)


## Возможности

- **Смотреть объект на карте:** План этажей, карточка комнаты, литера, договор и ставка
- **Сдать свободную площадь:** Отбор помещений по занятости, договор на литеру, предупреждение об окончании, история выезда
- **Закрыть месяц:** Аренда, электричество, опциональная пеня, постоянные и разовые расходы, поступления без договора
- **Найти расхождение:** Долг по договору, сверка показаний, распределения, корректировка суммы с причиной
- **Координировать работу:** Список задач, сроки, напоминания, контроль одновременного редактирования

## Архитектура

Модульный монолит на Python. В процессе `bot` работают aiogram, aiohttp и APScheduler. Сервисы передают расчёты чистым функциям домена и управляют записями через SQLAlchemy Async и asyncpg. Compose запускает PostgreSQL 16, затем Alembic и приложение. [Компоненты, границы и ограничения](docs/ARCHITECTURE.md)

**Как проходит оплата:**

1. Оператор выбирает месяц в веб-кабинете.
2. База блокирует договор и регистрирует форму.
3. Сервис проверяет остаток, блокирует начисления и записывает распределения.
4. Транзакция фиксируется, кабинет показывает обновлённые остатки.

<details>
<summary><strong>Диаграмма последовательности</strong></summary>

```mermaid
sequenceDiagram
    actor U as Оператор
    participant W as Веб-кабинет
    participant S as Сервис оплат
    participant D as PostgreSQL
    U->>W: Оплатить месяц
    W->>D: Блокировка договора и регистрация формы
    W->>S: Проверить остаток и провести оплату
    S->>D: Заблокировать начисления и записать доли
    W->>D: COMMIT
    D-->>W: Платёж зафиксирован
    W-->>U: Новые остатки
```

</details>

### Структура данных

`Tenant` и `Premises` связаны договором `Lease`. Его обязательства (`Charge`) и фактические поступления (`Payment`) связаны через `PaymentAllocation`. Показания принадлежат счётчику помещения, а не арендатору. [ER-диаграммы, ключи и ограничения](docs/DATABASE.md) · [Модели](app/db/models.py)

### Инженерные решения

- **Одновременная оплата.** Обработчик блокирует договор и проверяет остаток под блокировкой. Ошибка откатывает и финансовые записи, и регистрацию формы.
- **Повтор операции.** Подписанный код защищает одну отправку. Внешний ID помогает распознать тот же перевод в другой форме. Без ID одинаковые ручные платежи могут пройти дважды.
- **История расчётов.** Условия выбираются на расчётный месяц. Неизвестные тарифы требуют сверки.
- **Простой планировщика.** Один проход восстанавливает до трёх месяцев. Каждая транзакция фиксирует результат и контрольную точку вместе. Первый запуск начинает с текущего месяца.

[Восемь решений с кодом и тестами](docs/ENGINEERING.md) · [Доступ и защита данных](docs/SECURITY.md)

## Модули

Подробный разбор сценариев. Нажмите на превью или ссылку под ним, чтобы открыть запись. [Сценарии](docs/VIDEO_GUIDE.md) · [Чек-лист и все пути](docs/VIDEO_CHECKLIST.md)

<details>
<summary><strong>01–06 · Кабинет и договоры</strong></summary>

<a name="demo-01"></a>

### 01 · Вход через Telegram

<p align="left">
<!-- media:01-authorization -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><img src="docs/media/cards/01-authorization.jpg" alt="Смотреть видео «Вход через Telegram»" width="144"></a>
<!-- /media:01-authorization -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><strong>Смотреть видео</strong></a>
</p>

Оператор получает одноразовый ключ в личном чате и открывает кабинет. PostgreSQL хранит хеши, повторный вход заменяет прежний сеанс.

[`runner.py`](app/bot/runner.py) · [`keys.py`](app/web/keys.py) · [`auth.py`](app/web/auth.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-01)

<a name="demo-02"></a>

### 02 · Обзор и сроки

<p align="left">
<!-- media:02-dashboard -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><img src="docs/media/cards/02-dashboard.jpg" alt="Смотреть видео «Обзор и сроки»" width="144"></a>
<!-- /media:02-dashboard -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><strong>Смотреть видео</strong></a>
</p>

Перед началом дня оператор видит долг, расходы, поступления и начисления за свет. Список истекающих договоров ведёт прямо в карточку.

[`server.py`](app/web/server.py) · [`directory_service.py`](app/services/directory_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-02)

<a name="demo-03"></a>

### 03 · Помещения и занятость

<p align="left">
<!-- media:03-premises -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><img src="docs/media/cards/03-premises.jpg" alt="Смотреть видео «Помещения и занятость»" width="144"></a>
<!-- /media:03-premises -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><strong>Смотреть видео</strong></a>
</p>

Оператор заводит помещение и ищет свободную площадь. Список учитывает активные договоры, связи комнат и сохранённый признак занятости.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-03)

<a name="demo-04"></a>

### 04 · Карточка арендатора

<p align="left">
<!-- media:04-tenants -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><img src="docs/media/cards/04-tenants.jpg" alt="Смотреть видео «Карточка арендатора»" width="144"></a>
<!-- /media:04-tenants -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><strong>Смотреть видео</strong></a>
</p>

Создайте арендатора один раз для нескольких договоров. Сервис проверяет формат идентификатора, а запросы ограничены арендодателем.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-04)

<a name="demo-05"></a>

### 05 · Создание и изменение договора

<p align="left">
<!-- media:05-lease-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><img src="docs/media/cards/05-lease-management.jpg" alt="Смотреть видео «Создание и изменение договора»" width="144"></a>
<!-- /media:05-lease-management -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><strong>Смотреть видео</strong></a>
</p>

Свяжите арендатора с литерой и задайте срок, сумму и день оплаты. Сервис пересчитает занятость и запишет условия в историю.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [`terms.py`](app/services/terms.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-05)

<a name="demo-06"></a>

### 06 · Завершение, продление и история

<p align="left">
<!-- media:06-lease-lifecycle -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><img src="docs/media/cards/06-lease-lifecycle.jpg" alt="Смотреть видео «Завершение, продление и история»" width="144"></a>
<!-- /media:06-lease-lifecycle -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><strong>Смотреть видео</strong></a>
</p>

Измените срок или зафиксируйте выезд. Договор переходит в историю, его начисления и оплаты остаются доступны.

[`directory_service.py`](app/services/directory_service.py) · [`directory.py`](app/web/directory.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-06)


</details>

<details>
<summary><strong>08–13 · Начисления, оплаты и счётчики</strong></summary>

<a name="demo-08"></a>

### 08 · Распределение платежа

<p align="left">
<!-- media:08-payment-allocation -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><img src="docs/media/cards/08-payment-allocation.jpg" alt="Смотреть видео «Распределение платежа»" width="144"></a>
<!-- /media:08-payment-allocation -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><strong>Смотреть видео</strong></a>
</p>

Оплатите аренду и свет одним поступлением за месяц. Для произвольной суммы сервис сначала погашает старые долги и сохраняет каждую долю.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`allocation.py`](app/domain/allocation.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-08)

<a name="demo-09"></a>

### 09 · Частичная оплата и переплата

<p align="left">
<!-- media:09-partial-payments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><img src="docs/media/cards/09-partial-payments.jpg" alt="Смотреть видео «Частичная оплата и переплата»" width="144"></a>
<!-- /media:09-partial-payments -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><strong>Смотреть видео</strong></a>
</p>

Получив 20 000 ₽ из 50 000 ₽, оператор видит долг 30 000 ₽. Излишек произвольного платежа учитывается отдельно от погашенного долга.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`report_service.py`](app/services/report_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-09)

<a name="demo-10"></a>

### 10 · Повторная отправка и банковский ID

<p align="left">
<!-- media:10-payment-idempotency -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><img src="docs/media/cards/10-payment-idempotency.jpg" alt="Смотреть видео «Повторная отправка и банковский ID»" width="144"></a>
<!-- /media:10-payment-idempotency -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><strong>Смотреть видео</strong></a>
</p>

Повторите ввод с тем же внешним ID в новой форме. Уникальный хеш защищает поступление, а подписанный одноразовый код защищает саму форму.

[`auth.py`](app/web/auth.py) · [`finance.py`](app/web/finance.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-10)

<a name="demo-11"></a>

### 11 · Начисление за электричество

<p align="left">
<!-- media:11-electricity -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><img src="docs/media/cards/11-electricity.jpg" alt="Смотреть видео «Начисление за электричество»" width="144"></a>
<!-- /media:11-electricity -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><strong>Смотреть видео</strong></a>
</p>

Оператор вводит накопленное показание. Сервис вычисляет расход, выбирает тариф и коэффициент периода и обновляет начисление.

[`billing_service.py`](app/services/billing_service.py) · [`billing.py`](app/domain/billing.py) · [`finance.py`](app/web/finance.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-11)

<a name="demo-12"></a>

### 12 · Счётчики и показания

<p align="left">
<!-- media:12-meter-readings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><img src="docs/media/cards/12-meter-readings.jpg" alt="Смотреть видео «Счётчики и показания»" width="144"></a>
<!-- /media:12-meter-readings -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><strong>Смотреть видео</strong></a>
</p>

Добавьте прибор и задайте начальный отсчёт. При исправлении замера сервис проверяет соседние значения и пересчитывает следующий интервал.

[`directory.py`](app/web/directory.py) · [`reading_service.py`](app/services/reading_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-12)

<a name="demo-13"></a>

### 13 · Ручная сверка

<p align="left">
<!-- media:13-electricity-review -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><img src="docs/media/cards/13-electricity-review.jpg" alt="Смотреть видео «Ручная сверка»" width="144"></a>
<!-- /media:13-electricity-review -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><strong>Смотреть видео</strong></a><br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review-extra.mp4">Дополнительная запись сверки</a>
</p>

При неоднозначности или отсутствии договора показание сохраняется для сверки. Оператор видит предупреждение до того, как распределит расход вручную.

[`billing_service.py`](app/services/billing_service.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-13)


</details>

<details>
<summary><strong>14–16 · Учёт</strong></summary>

<a name="demo-14"></a>

### 14 · Расходы

<p align="left">
<!-- media:14-expenses -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><img src="docs/media/cards/14-expenses.jpg" alt="Смотреть видео «Расходы»" width="144"></a>
<!-- /media:14-expenses -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><strong>Смотреть видео</strong></a>
</p>

Запишите ремонт за выбранный месяц. Ручные расходы допускают несколько строк, а для постоянных затрат действует уникальность по категории и месяцу.

[`expense_service.py`](app/services/expense_service.py) · [`finance.py`](app/web/finance.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-14)

<a name="demo-15"></a>

### 15 · Поступления без договора

<p align="left">
<!-- media:15-standalone-receipts -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><img src="docs/media/cards/15-standalone-receipts.jpg" alt="Смотреть видео «Поступления без договора»" width="144"></a>
<!-- /media:15-standalone-receipts -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><strong>Смотреть видео</strong></a>
</p>

Отразите поступление без привязки к арендатору. Отдельная запись увеличивает итог месяца, сохраняя прежние остатки договоров.

[`finance.py`](app/web/finance.py) · [`report_service.py`](app/services/report_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-15)

<a name="demo-16"></a>

### 16 · Корректировки и аудит

<p align="left">
<!-- media:16-financial-adjustments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><img src="docs/media/cards/16-financial-adjustments.jpg" alt="Смотреть видео «Корректировки и аудит»" width="144"></a>
<!-- /media:16-financial-adjustments -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><strong>Смотреть видео</strong></a>
</p>

Исправьте начисление или расход с пояснением. Сервис в той же транзакции сохранит старую и новую суммы, причину и доступные данные оператора.

[`payments.py`](app/web/payments.py) · [`adjustment_service.py`](app/services/adjustment_service.py) · [`test_expenses_adjustments.py`](tests/test_expenses_adjustments.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-16)


</details>

<details>
<summary><strong>20–25 · Команда и инженерные сценарии</strong></summary>

<a name="demo-20"></a>

### 20 · Задачи сотрудников

<p align="left">
<!-- media:20-task-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><img src="docs/media/cards/20-task-management.jpg" alt="Смотреть видео «Задачи сотрудников»" width="144"></a>
<!-- /media:20-task-management -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><strong>Смотреть видео</strong></a>
</p>

Назначьте задачу, задайте срок и закройте её вместе с другими. Сервис сохраняет дату завершения, а пакетное действие сверяет версии записей.

[`tasks.py`](app/web/tasks.py) · [`task_service.py`](app/services/task_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-20)

<a name="demo-21"></a>

### 21 · Напоминания

<p align="left">
<!-- media:21-notifications -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><img src="docs/media/cards/21-notifications.jpg" alt="Смотреть видео «Напоминания»" width="144"></a>
<!-- /media:21-notifications -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><strong>Смотреть видео</strong></a>
</p>

Откройте задачу из напоминания. Планировщик создаёт записи очереди, а кабинет показывает непрочитанные и ведёт к связанной карточке.

[`jobs.py`](app/scheduler/jobs.py) · [`notification_service.py`](app/services/notification_service.py) · [`tasks.py`](app/web/tasks.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-21)

<a name="demo-22"></a>

### 22 · Условия расчёта

<p align="left">
<!-- media:22-financial-settings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><img src="docs/media/cards/22-financial-settings.jpg" alt="Смотреть видео «Условия расчёта»" width="144"></a>
<!-- /media:22-financial-settings -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><strong>Смотреть видео</strong></a>
</p>

Администратор обновляет тариф. При следующем расчёте сервис выбирает последнюю известную версию, действовавшую в нужном месяце.

[`settings.py`](app/web/settings.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-22)


<a name="demo-23"></a>

### 23 · Полномочия оператора

Бухгалтер может посмотреть настройки. Изменять их может администратор. При сохранении сервер заново проверяет полномочия пользователя.

[`access.py`](app/bot/access.py) · [`server.py`](app/web/server.py) · [`settings.py`](app/web/settings.py)

<a name="demo-24"></a>

### 24 · Конфликт версий

Если два оператора открыли одну карточку арендатора, первое сохранение обновляет её версию. Второй оператор при попытке сохранить старую форму увидит «Запись изменилась» (HTTP 409). Ему нужно обновить карточку, сверить изменения коллеги и внести свою правку.

[`revisions.py`](app/web/revisions.py) · [`directory.py`](app/web/directory.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py)

<a name="demo-25"></a>

### 25 · Технический разбор

Регрессионные тесты выполняются на PostgreSQL. Финансовая сверка проверяет согласованность начислений, платежей и распределений. В замере на 500 синтетических объектах два отчёта выполнили 8 SQL-запросов вместо 2 007 при тех же финансовых итогах.

[`test_report_load.py`](tests/test_report_load.py) · [`check_finances.py`](app/scripts/check_finances.py) · [`tests.yml`](.github/workflows/tests.yml) · [Замер](docs/PERFORMANCE.md)

</details>

## Запуск

Для первого знакомства используйте [изолированный демостенд](docs/DEMO.md). Синтетические данные и проверка балансов работают без Telegram. Для входа в интерфейс нужен отдельный бот.

Для новой локальной установки из чистой копии подготовьте `.env` по [инструкции](docs/DEPLOYMENT.md). Укажите локальные параметры БД, отдельный `BOT_TOKEN`, `ADMIN_IDS`, `WEB_ENABLED=true` и `PUBLIC_BASE_URL=http://127.0.0.1:8080`. Оставьте привязку к loopback и тестовый сброс выключенным.

```bash
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
docker compose ps
```

Откройте `http://127.0.0.1:8080/app/` и запросите `/webkey` в личном чате бота. [Локальная установка](docs/LOCAL_SETUP.md) · [Обновление и откат](docs/DEPLOYMENT.md) · [Эксплуатация](docs/OPERATIONS.md)

## Разработка и тесты

В [инструкции для тестов](docs/TESTING.md) приведены команды для Python 3.11, временной PostgreSQL 16 и `TEST_DATABASE_URL`. После подготовки выполните `python -m pytest -q`. Набор включает конкурентные транзакции, миграции и HTTP-запросы к кабинету. Для финансовой сверки используйте `python -m app.scripts.check_finances` только в окружении нужной базы.

**Оператору** · [Подготовка данных](docs/instructions/1_dannye_ot_buhgaltera.md) · [Первичный ввод](docs/instructions/2_pervichnyy_vvod.md) · [Ежемесячная работа](docs/instructions/3_ezhemesyachnaya_rabota.md) · [Изменения и отчёты](docs/instructions/4_izmeneniya_i_otchety.md)

## Бизнес-эффект

Кабинет закрывает месяц целиком: карта и занятость, договоры, аренда, электричество, пеня, платежи, расходы, долги, сверка, задачи и напоминания. Оценка ниже учитывает все рабочие функции.

- **Общая площадь:** 10 000+ м²
- **Пользователи:** 5
- **Помещения:** 45+
- **Финансовые операции в месяц:** 45+
- **Арендаторы:** 30+
- **Экономия времени:** ≈ 35 ч/мес.
- **Договоры:** 30+
- **В эксплуатации:** С августа 2026 г.

**Расчётная оценка:** сумма экономии по функциям = 2 100 минут = 35 часов в месяц (около 420 часов в год).

<details>
<summary><strong>Подробный расчёт экономии</strong></summary>

- **Автоначисление аренды:** 30 договоров × 8 мин = 240 мин
- **Электричество по показаниям:** 30 договоров × 10 мин = 300 мин
- **Пеня и просрочка:** 30 договоров × 4 мин = 120 мин
- **Разнос платежей:** 45 операций × 8 мин = 360 мин
- **Частичная оплата и переплата:** 15 случаев × 6 мин = 90 мин
- **Долги и месячный отчёт:** 1 сводка × 180 мин = 180 мин
- **Счётчики, показания и сверка:** 45 помещений × 4 мин = 180 мин
- **Расходы, включая постоянные:** 12 записей × 5 мин = 60 мин
- **Поступления без договора:** 8 записей × 5 мин = 40 мин
- **Карта, планы и занятость:** 20 обращений × 6 мин = 120 мин
- **Сроки договоров и история:** 30 договоров × 3 мин = 90 мин
- **Задачи и напоминания:** 20 задач × 5 мин = 100 мин
- **Корректировки и аудит:** 10 правок × 8 мин = 80 мин
- **Ручная сверка показаний:** 5 случаев × 12 мин = 60 мин
- **Вход, права и контроль версий:** 5 операторов × 16 мин = 80 мин

**Итого** · **2 100 мин** · **35 ч/мес.**

</details>

Оценка основана на допущениях по масштабу объекта, а не на замерах рабочего времени.

## Автор

<p align="center">
  <strong>Дубровский Дмитрий</strong><br>
  Project Manager · Data Engineer · коммерческий опыт 3+ года<br>
  GitHub · <a href="https://github.com/mitanemita">mitanemita</a> ·
  Telegram · <a href="https://t.me/dmitriydubr">@dmitriydubr</a>
</p>
