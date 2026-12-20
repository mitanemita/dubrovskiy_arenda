**Русский** · [English](README.en.md)

# Dubrovskiy Arenda

**Commercial Real Estate Management & Financial Automation Platform**

[![Tests · main](https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml?query=branch%3Amain)
![Python 3.11](https://img.shields.io/badge/Python-3.11-326a9c)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-365d78)
![SQLAlchemy 2 async](https://img.shields.io/badge/SQLAlchemy-2_async-8b4744)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-167990)

**В разработке** — автоматический приём квитанций об оплате через n8n.

Специализированная ERP для коммерческой недвижимости. Несколько операторов одного арендодателя ведут помещения, договоры, расчёты и задачи в веб-кабинете. Telegram выдаёт ключи входа.

Интерактивная карта базы — главный экран объекта: комнаты на плане, литера, договор, ставка, состояние и коммуникации.

**Как учесть один перевод за аренду и электричество?** Платёж хранится один раз. Распределения связывают его с начислениями, частичная оплата оставляет видимый долг, а нераспределённая сумма попадает в сводку отдельно. Если расход одного счётчика нельзя однозначно отнести к договору, оператор получает запрос на сверку.

[Карта](#interactive-map) · [Результаты](#результаты) · [Обзор](#demo-00) · [Возможности](#возможности) · [Архитектура](#архитектура) · [Модули](#модули) · [Запуск](#запуск) · [Тесты](#разработка-и-тесты) · [Эффект](#бизнес-эффект) · [Автор](#автор)

<a name="interactive-map"></a>

## Интерактивная карта

На плане базы оператор выбирает комнату и сразу видит её номер, площадь, состояние и коммуникации. Литера собирает комнаты в договорный объект: арендатор и ставка относятся к договору, площадь и состояние — к отдельной комнате. Можно назначить одну литеру нескольким контурам, разделить их снова или снять литеру, оставив комнату на плане. Из литеры открывается действующий договор. Редактирование карточки комнаты показано в локальной тестовой сборке 2026.12.17.1; эта доработка ещё не включена в опубликованную версию.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`server.py`](app/web/server.py)

<a name="demo-18"></a>

### 18 · Карта недвижимости

Сопоставьте статус комнаты и аренду по литере. На полном плане видны этажи, выбранная комната и сведения о ней.

[`server.py`](app/web/server.py) · [`karta_service.py`](app/services/karta_service.py) · [`test_karta_report.py`](tests/test_karta_report.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-18)

<!-- media:18-interactive-map -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><img src="docs/media/thumbnails/18-interactive-map.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4)
<!-- /media:18-interactive-map -->

<a name="demo-19"></a>

### 19 · Планы и контуры

Откройте комнату на карте, измените её состояние и коммуникации. У соседней комнаты своя карточка. Объедините комнаты одной литерой, разделите их снова или снимите литеру. Из литеры откройте действующий договор и посмотрите арендатора и ставку.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-19)

<!-- media:19-technical-floor-plans -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><img src="docs/media/thumbnails/19-technical-floor-plans.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4)
<!-- /media:19-technical-floor-plans -->

## Результаты

| Что проверяли | Результат | Подтверждение |
| --- | --- | --- |
| Регрессии на PostgreSQL 16 | 205 → 223 → **238 тестов** за два этапа, всего +33 | [Три запуска CI](docs/TESTING.md) |
| Два отчёта, 500 объектов | **2 007 → 8 SQL-запросов** (−99,6%), 920,61 → 253,07 мс (×3,64) при совпавших итогах | [Замер первого этапа](docs/PERFORMANCE.md) |
| Целостность данных | 27 последовательных миграций, 11 проверок финансовых данных | [Схема](docs/DATABASE.md) · [Проверки](app/scripts/check_finances.py) |
| Сборка и качество | **3 из 3** заданий прошли, включая сборку Docker и проверку UID | [CI для `174afa9`](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277) |

Значок CI отслеживает `main`. Цифры зафиксированы для указанной ревизии и предыдущих контрольных точек. Восстановление копии проверялось на синтетической базе.

### Производительность и оптимизация SQL

Сервис получает начисления сразу по группе договоров, а расход и оплату агрегирует отдельно по помещениям. Во **второй серии**, на временной PostgreSQL с `fsync=off`, пара вызовов заняла 795,67 мс для 500 договоров и 2 136,64 мс для 5 000. В обоих случаях выполнено 8 запросов. Это одиночные замеры без конкурентной нагрузки. [Методика и команды](docs/PERFORMANCE.md) · [Тест бюджета запросов](tests/test_report_load.py)

<a name="demo-00"></a>

## 00 · Обзор проекта

Проследите путь от помещения до месячного отчёта. Веб-кабинет связывает договор, начисление, распределённый платёж и остаток долга.

[`server.py`](app/web/server.py) · [`report_service.py`](app/services/report_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-00)

<!-- media:00-project-overview -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><img src="docs/media/thumbnails/00-project-overview.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4)
<!-- /media:00-project-overview -->

## Возможности

| Задача | Как работает кабинет |
| --- | --- |
| Смотреть объект на карте | План этажей, карточка комнаты, литера, договор и ставка |
| Сдать свободную площадь | Отбор помещений по занятости, договор на литеру, предупреждение об окончании, история выезда |
| Закрыть месяц | Аренда, электричество, опциональная пеня, постоянные и разовые расходы, поступления без договора |
| Найти расхождение | Долг по договору, сверка показаний, распределения, корректировка суммы с причиной |
| Координировать работу | Список задач, сроки, напоминания, контроль одновременного редактирования |

## Архитектура

Модульный монолит на Python. В процессе `bot` работают aiogram, aiohttp и APScheduler. Сервисы передают расчёты чистым функциям домена и управляют записями через SQLAlchemy Async и asyncpg. Compose запускает PostgreSQL 16, затем Alembic и приложение. [Компоненты, границы и ограничения](docs/ARCHITECTURE.md)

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

### Структура данных

`Tenant` и `Premises` связаны договором `Lease`. Его обязательства (`Charge`) и фактические поступления (`Payment`) связаны через `PaymentAllocation`. Показания принадлежат счётчику помещения, а не арендатору. [ER-диаграммы, ключи и ограничения](docs/DATABASE.md) · [Модели](app/db/models.py)

### Инженерные решения

- **Одновременная оплата.** Обработчик блокирует договор и проверяет остаток под блокировкой. Ошибка откатывает и финансовые записи, и регистрацию формы.
- **Повтор операции.** Подписанный код защищает одну отправку. Внешний ID помогает распознать тот же перевод в другой форме. Без ID одинаковые ручные платежи могут пройти дважды.
- **История расчётов.** Условия выбираются на расчётный месяц. Неизвестные тарифы требуют сверки.
- **Простой планировщика.** Один проход восстанавливает до трёх месяцев. Каждая транзакция фиксирует результат и контрольную точку вместе. Первый запуск начинает с текущего месяца.

[Восемь решений с кодом и тестами](docs/ENGINEERING.md) · [Доступ и защита данных](docs/SECURITY.md)

## Модули

21 видеодемонстрация доступна по кликабельным обложкам. Записи сделаны вертикально на телефоне, опубликованы как MP4. Разделы 23–25 доступны ниже в текстовом виде. [Сценарии](docs/VIDEO_GUIDE.md) · [Чек-лист и все пути](docs/VIDEO_CHECKLIST.md)

<details>
<summary><strong>01–06 · Кабинет и договоры</strong></summary>

<a name="demo-01"></a>

### 01 · Вход через Telegram

Оператор получает одноразовый ключ в личном чате и открывает кабинет. PostgreSQL хранит хеши, повторный вход заменяет прежний сеанс.

[`runner.py`](app/bot/runner.py) · [`keys.py`](app/web/keys.py) · [`auth.py`](app/web/auth.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-01)

<!-- media:01-authorization -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><img src="docs/media/thumbnails/01-authorization.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4)
<!-- /media:01-authorization -->

<a name="demo-02"></a>

### 02 · Обзор и сроки

Перед началом дня оператор видит долг, расходы, поступления и начисления за свет. Список истекающих договоров ведёт прямо в карточку.

[`server.py`](app/web/server.py) · [`directory_service.py`](app/services/directory_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-02)

<!-- media:02-dashboard -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><img src="docs/media/thumbnails/02-dashboard.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4)
<!-- /media:02-dashboard -->

<a name="demo-03"></a>

### 03 · Помещения и занятость

Оператор заводит помещение и ищет свободную площадь. Список учитывает активные договоры, связи комнат и сохранённый признак занятости.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-03)

<!-- media:03-premises -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><img src="docs/media/thumbnails/03-premises.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4)
<!-- /media:03-premises -->

<a name="demo-04"></a>

### 04 · Карточка арендатора

Создайте арендатора один раз для нескольких договоров. Сервис проверяет формат идентификатора, а запросы ограничены арендодателем.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-04)

<!-- media:04-tenants -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><img src="docs/media/thumbnails/04-tenants.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4)
<!-- /media:04-tenants -->

<a name="demo-05"></a>

### 05 · Создание и изменение договора

Свяжите арендатора с литерой и задайте срок, сумму и день оплаты. Сервис пересчитает занятость и запишет условия в историю.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [`terms.py`](app/services/terms.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-05)

<!-- media:05-lease-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><img src="docs/media/thumbnails/05-lease-management.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4)
<!-- /media:05-lease-management -->

<a name="demo-06"></a>

### 06 · Завершение, продление и история

Измените срок или зафиксируйте выезд. Договор переходит в историю, его начисления и оплаты остаются доступны.

[`directory_service.py`](app/services/directory_service.py) · [`directory.py`](app/web/directory.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-06)

<!-- media:06-lease-lifecycle -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><img src="docs/media/thumbnails/06-lease-lifecycle.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4)
<!-- /media:06-lease-lifecycle -->

</details>

<details>
<summary><strong>08–13 · Начисления, оплаты и счётчики</strong></summary>

<a name="demo-08"></a>

### 08 · Распределение платежа

Оплатите аренду и свет одним поступлением за месяц. Для произвольной суммы сервис сначала погашает старые долги и сохраняет каждую долю.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`allocation.py`](app/domain/allocation.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-08)

<!-- media:08-payment-allocation -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><img src="docs/media/thumbnails/08-payment-allocation.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4)
<!-- /media:08-payment-allocation -->

<a name="demo-09"></a>

### 09 · Частичная оплата и переплата

Получив 20 000 ₽ из 50 000 ₽, оператор видит долг 30 000 ₽. Излишек произвольного платежа учитывается отдельно от погашенного долга.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`report_service.py`](app/services/report_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-09)

<!-- media:09-partial-payments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><img src="docs/media/thumbnails/09-partial-payments.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4)
<!-- /media:09-partial-payments -->

<a name="demo-10"></a>

### 10 · Повторная отправка и банковский ID

Повторите ввод с тем же внешним ID в новой форме. Уникальный хеш защищает поступление, а подписанный одноразовый код защищает саму форму.

[`auth.py`](app/web/auth.py) · [`finance.py`](app/web/finance.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-10)

<!-- media:10-payment-idempotency -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><img src="docs/media/thumbnails/10-payment-idempotency.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4)
<!-- /media:10-payment-idempotency -->

<a name="demo-11"></a>

### 11 · Начисление за электричество

Оператор вводит накопленное показание. Сервис вычисляет расход, выбирает тариф и коэффициент периода и обновляет начисление.

[`billing_service.py`](app/services/billing_service.py) · [`billing.py`](app/domain/billing.py) · [`finance.py`](app/web/finance.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-11)

<!-- media:11-electricity -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><img src="docs/media/thumbnails/11-electricity.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4)
<!-- /media:11-electricity -->

<a name="demo-12"></a>

### 12 · Счётчики и показания

Добавьте прибор и задайте начальный отсчёт. При исправлении замера сервис проверяет соседние значения и пересчитывает следующий интервал.

[`directory.py`](app/web/directory.py) · [`reading_service.py`](app/services/reading_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-12)

<!-- media:12-meter-readings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><img src="docs/media/thumbnails/12-meter-readings.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4)
<!-- /media:12-meter-readings -->

<a name="demo-13"></a>

### 13 · Ручная сверка

При неоднозначности или отсутствии договора показание сохраняется для сверки. Оператор видит предупреждение до того, как распределит расход вручную.

[`billing_service.py`](app/services/billing_service.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-13)

<!-- media:13-electricity-review -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><img src="docs/media/thumbnails/13-electricity-review.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4) · [Дополнительная запись сверки](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review-extra.mp4)
<!-- /media:13-electricity-review -->

</details>

<details>
<summary><strong>14–16 · Учёт</strong></summary>

<a name="demo-14"></a>

### 14 · Расходы

Запишите ремонт за выбранный месяц. Ручные расходы допускают несколько строк, а для постоянных затрат действует уникальность по категории и месяцу.

[`expense_service.py`](app/services/expense_service.py) · [`finance.py`](app/web/finance.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-14)

<!-- media:14-expenses -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><img src="docs/media/thumbnails/14-expenses.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4)
<!-- /media:14-expenses -->

<a name="demo-15"></a>

### 15 · Поступления без договора

Отразите поступление без привязки к арендатору. Отдельная запись увеличивает итог месяца, сохраняя прежние остатки договоров.

[`finance.py`](app/web/finance.py) · [`report_service.py`](app/services/report_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-15)

<!-- media:15-standalone-receipts -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><img src="docs/media/thumbnails/15-standalone-receipts.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4)
<!-- /media:15-standalone-receipts -->

<a name="demo-16"></a>

### 16 · Корректировки и аудит

Исправьте начисление или расход с пояснением. Сервис в той же транзакции сохранит старую и новую суммы, причину и доступные данные оператора.

[`payments.py`](app/web/payments.py) · [`adjustment_service.py`](app/services/adjustment_service.py) · [`test_expenses_adjustments.py`](tests/test_expenses_adjustments.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-16)

<!-- media:16-financial-adjustments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><img src="docs/media/thumbnails/16-financial-adjustments.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4)
<!-- /media:16-financial-adjustments -->

</details>

<details>
<summary><strong>20–25 · Команда и инженерные сценарии</strong></summary>

<a name="demo-20"></a>

### 20 · Задачи сотрудников

Назначьте задачу, задайте срок и закройте её вместе с другими. Сервис сохраняет дату завершения, а пакетное действие сверяет версии записей.

[`tasks.py`](app/web/tasks.py) · [`task_service.py`](app/services/task_service.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-20)

<!-- media:20-task-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><img src="docs/media/thumbnails/20-task-management.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4)
<!-- /media:20-task-management -->

<a name="demo-21"></a>

### 21 · Напоминания

Откройте задачу из напоминания. Планировщик создаёт записи очереди, а кабинет показывает непрочитанные и ведёт к связанной карточке.

[`jobs.py`](app/scheduler/jobs.py) · [`notification_service.py`](app/services/notification_service.py) · [`tasks.py`](app/web/tasks.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-21)

<!-- media:21-notifications -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><img src="docs/media/thumbnails/21-notifications.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4)
<!-- /media:21-notifications -->

<a name="demo-22"></a>

### 22 · Условия расчёта

Администратор обновляет тариф. При следующем расчёте сервис выбирает последнюю известную версию, действовавшую в нужном месяце.

[`settings.py`](app/web/settings.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Сценарий](docs/VIDEO_GUIDE.md#shot-22)

<!-- media:22-financial-settings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><img src="docs/media/thumbnails/22-financial-settings.jpg" alt="Открыть или скачать видео" width="240"></a>

[Открыть или скачать видео](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4)
<!-- /media:22-financial-settings -->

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

Планировщик автоматически формирует ежемесячные начисления, распределение платежей сокращает ручную обработку, а предупреждения упрощают сверку.

| Масштаб | Значение | Работа команды | Значение |
| --- | --- | --- | --- |
| Общая площадь | 10 000+ м² | Пользователи | 5 |
| Помещения | 45+ | Финансовые операции в месяц | 45+ |
| Арендаторы | 30+ | Экономия времени | ≈ 10 ч/мес. |
| Договоры | 30+ | В эксплуатации | С августа 2026 г. |

**Расчётная оценка:** 45 финансовых операций × 10 минут сокращённой ручной работы + 30 договоров × 5 минут на формирование ежемесячных начислений = 10 часов в месяц (около 120 часов в год). Оценка основана на допущениях, а не на замерах рабочего времени.

## Автор

GitHub · [mitanemita](https://github.com/mitanemita)

| Профиль | Сведения автора |
| --- | --- |
| Имя | Дубровский Дмитрий |
| Специализация | Project Manager · Data Engineer |
| Коммерческий опыт | 3+ года |
| Контакты | Telegram: [@dmitriydubr](https://t.me/dmitriydubr) |
