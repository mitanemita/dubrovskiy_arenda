[Русский](README.md) · **English**

# Dubrovskiy Arenda

**Commercial Real Estate Management & Financial Automation Platform**

[![Tests · main](https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml?query=branch%3Amain)
![Python 3.11](https://img.shields.io/badge/Python-3.11-326a9c)
![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-365d78)
![SQLAlchemy 2 async](https://img.shields.io/badge/SQLAlchemy-2_async-8b4744)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-167990)

**In development:** automated intake of payment receipts through n8n.

A commercial real estate ERP for one landlord and multiple operators. Staff manage space, leases, billing and operational tasks in a web dashboard. Telegram provides single-use sign-in keys.

The interactive property map is the main view of the site: rooms on the floor plan, the building section, the lease, the rent, room condition and utilities.

**What happens when one transfer covers rent and electricity?** The system records one payment and links its allocations to individual charges. A partial payment leaves a visible balance. Unallocated funds enter the monthly total separately. When two leases could claim the same meter reading, the system flags the period for review.

[Map](#interactive-map) · [Results](#results) · [Overview](#demo-00) · [Features](#features) · [Architecture](#architecture) · [Modules](#modules) · [Quick start](#quick-start) · [Testing](#testing) · [Business impact](#business-impact) · [Author](#author)

<a name="interactive-map"></a>

## Interactive property map

On the site plan an operator selects a room and sees its number, area, condition and utilities. A building section groups rooms for the lease: the tenant and rent belong to the contract, while area and condition belong to the individual room. Several contours can share one section, then be split again, or the section label can be cleared while the room stays on the plan. The active lease opens from the section. Room-card editing is shown in local preview build 2026.12.17.1 and is pending publication.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`server.py`](app/web/server.py)

<a name="demo-18"></a>

### 18 · Interactive property map

Compare a room’s status with rent for the entire section. The full plan shows floors, the selected room and its details.

[`server.py`](app/web/server.py) · [`karta_service.py`](app/services/karta_service.py) · [`test_karta_report.py`](tests/test_karta_report.py) · [Script](docs/VIDEO_GUIDE.md#shot-18)

<!-- media:18-interactive-map -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><img src="docs/media/thumbnails/18-interactive-map.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4)
<!-- /media:18-interactive-map -->

<a name="demo-19"></a>

### 19 · Floor plans and contours

Edit a room’s condition and utilities directly on the floor plan. Each room has its own details. Group rooms under one section, split them again or clear the section label. Open the section’s active lease to review its tenant and rent.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Script](docs/VIDEO_GUIDE.md#shot-19)

<!-- media:19-technical-floor-plans -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><img src="docs/media/thumbnails/19-technical-floor-plans.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4)
<!-- /media:19-technical-floor-plans -->

## Results

| Scope | Evidence | Details |
| --- | --- | --- |
| PostgreSQL 16 regression suite | 205 → 223 → **238 passing tests**, 33 more across two audit stages | [Three CI runs](docs/TESTING.md) |
| Two reports on 500 synthetic records | **2,007 → 8 SQL statements** (−99.6%), 920.61 → 253.07 ms (3.64× faster), matching financial results | [Stage one](docs/PERFORMANCE.md) |
| Data integrity | 27 sequential migrations and 11 read-only financial checks | [Schema](docs/DATABASE.md) · [Checks](app/scripts/check_finances.py) |
| Build and quality gates | **3 of 3** jobs passed, including a Docker build and non-root UID check | [CI at `174afa9`](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277) |

The badge follows `audit/production-reliability`. Metrics refer to the audit milestones above. The restore exercise used a synthetic database. Detailed guides and the operator interface are in Russian.

### Performance & SQL Optimization

The reporting service fetches charges in batches and aggregates usage and bill totals independently per unit. In a **separate second series** on temporary PostgreSQL with `fsync=off`, the two calls took 795.67 ms for 500 leases and 2,136.64 ms for 5,000. Both executed eight statements. These are single samples without concurrent traffic. [Method and commands](docs/PERFORMANCE.md) · [Query budget test](tests/test_report_load.py)

<a name="demo-00"></a>

## 00 · Project walkthrough

Follow one unit through a lease, a charge, a payment allocation and the month-end balance. The dashboard and the detailed report use the same reporting service.

[`server.py`](app/web/server.py) · [`report_service.py`](app/services/report_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-00)

<!-- media:00-project-overview -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><img src="docs/media/thumbnails/00-project-overview.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4)
<!-- /media:00-project-overview -->

## Features

| Operator goal | Workflow |
| --- | --- |
| See the site on the map | Floor plan, room card, building section, lease and rent |
| Lease available space | Filter vacancies, lease a building section, track expiry, retain move-out history |
| Close a month | Bill rent and electricity, optionally assess late fees, track recurring costs, manual expenses and standalone receipts |
| Explain a discrepancy | Inspect outstanding balances, review meter readings and payment splits, document amount corrections |
| Coordinate work | Assign tasks, track due dates and reminders, reject stale edits |

## Architecture

A Python modular monolith runs aiogram, aiohttp and APScheduler in the `bot` process. Services delegate calculations to pure domain functions and persist changes with SQLAlchemy Async and asyncpg. Compose starts PostgreSQL 16, runs Alembic and then starts the application. [Components, boundaries and scaling limits](docs/ARCHITECTURE.md)

```mermaid
sequenceDiagram
    actor U as Operator
    participant W as Web dashboard
    participant S as Payment service
    participant D as PostgreSQL
    U->>W: Settle month
    W->>D: Lock lease and claim form
    W->>S: Check balance and settle
    S->>D: Lock charges and write allocations
    W->>D: COMMIT
    D-->>W: Payment committed
    W-->>U: Updated balances
```

### Data model

A `Lease` connects a `Tenant` to `Premises`. A `PaymentAllocation` links each portion of a `Payment` to its `Charge`. Meter readings follow the physical unit even when tenants change. [ER diagrams, keys and constraints](docs/DATABASE.md) · [Models](app/db/models.py)

### Engineering Highlights

- **Concurrent payments.** The handler locks the lease and rechecks balances while holding row locks. A rollback also releases the form claim.
- **Retries.** A signed nonce covers one submission. An optional bank reference identifies the same transfer across forms. Without it, two identical manual receipts may both succeed.
- **Historical terms.** Calculations use terms effective in the billing month. Unknown historical rates require operator review.
- **Scheduler recovery.** One pass processes up to three months, committing each month and its checkpoint together. Without a checkpoint, recovery starts in the current month.

[Eight decisions with code and tests](docs/ENGINEERING.md) · [Access and data protection](docs/SECURITY.md)

## Modules

21 video demos are available through clickable covers. Portrait phone recordings are published as MP4. Sections 23–25 are written walkthroughs. [Recording scripts](docs/VIDEO_GUIDE.md) · [Checklist and paths](docs/VIDEO_CHECKLIST.md)

<details>
<summary><strong>01–06 · Dashboard and leases</strong></summary>

<a name="demo-01"></a>

### 01 · Telegram sign-in

An operator requests a single-use key in a private chat. PostgreSQL stores digests and a successful sign-in replaces the previous session.

[`runner.py`](app/bot/runner.py) · [`keys.py`](app/web/keys.py) · [`auth.py`](app/web/auth.py) · [Script](docs/VIDEO_GUIDE.md#shot-01)

<!-- media:01-authorization -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><img src="docs/media/thumbnails/01-authorization.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4)
<!-- /media:01-authorization -->

<a name="demo-02"></a>

### 02 · Dashboard and deadlines

The operator sees receipts, expenses, electricity charges and outstanding debt. The expiry query links upcoming deadlines to lease records.

[`server.py`](app/web/server.py) · [`directory_service.py`](app/services/directory_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-02)

<!-- media:02-dashboard -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><img src="docs/media/thumbnails/02-dashboard.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4)
<!-- /media:02-dashboard -->

<a name="demo-03"></a>

### 03 · Units and occupancy

Create a unit and filter vacancies. Occupancy combines active leases, room groupings and the stored occupancy flag.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-03)

<!-- media:03-premises -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><img src="docs/media/thumbnails/03-premises.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4)
<!-- /media:03-premises -->

<a name="demo-04"></a>

### 04 · Tenant records

Reuse one tenant across multiple leases. The directory validates identifier format and scopes record lookups to the landlord.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-04)

<!-- media:04-tenants -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><img src="docs/media/thumbnails/04-tenants.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4)
<!-- /media:04-tenants -->

<a name="demo-05"></a>

### 05 · Lease management

Bind a tenant to a building section and set rent, term and due day. The service updates occupancy and records the financial terms.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [`terms.py`](app/services/terms.py) · [Script](docs/VIDEO_GUIDE.md#shot-05)

<!-- media:05-lease-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><img src="docs/media/thumbnails/05-lease-management.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4)
<!-- /media:05-lease-management -->

<a name="demo-06"></a>

### 06 · Lease lifecycle

Extend a term or record a move-out. Ended leases move to history while their charges and payments remain accessible.

[`directory_service.py`](app/services/directory_service.py) · [`directory.py`](app/web/directory.py) · [Script](docs/VIDEO_GUIDE.md#shot-06)

<!-- media:06-lease-lifecycle -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><img src="docs/media/thumbnails/06-lease-lifecycle.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4)
<!-- /media:06-lease-lifecycle -->

</details>

<details>
<summary><strong>08–13 · Billing, payments and meters</strong></summary>

<a name="demo-08"></a>

### 08 · Payment allocation

Settle rent and electricity in one monthly payment. For an unrestricted receipt the allocator covers older balances first and persists each split.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`allocation.py`](app/domain/allocation.py) · [Script](docs/VIDEO_GUIDE.md#shot-08)

<!-- media:08-payment-allocation -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><img src="docs/media/thumbnails/08-payment-allocation.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4)
<!-- /media:08-payment-allocation -->

<a name="demo-09"></a>

### 09 · Partial payments and excess funds

Collecting RUB 20,000 against RUB 50,000 leaves RUB 30,000 due. Excess from an unrestricted payment stays separate from the allocated amount.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`report_service.py`](app/services/report_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-09)

<!-- media:09-partial-payments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><img src="docs/media/thumbnails/09-partial-payments.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4)
<!-- /media:09-partial-payments -->

<a name="demo-10"></a>

### 10 · Duplicate prevention

Retry a receipt in a new form with the same external ID. A unique digest protects the receipt while a signed single-use nonce protects the form.

[`auth.py`](app/web/auth.py) · [`finance.py`](app/web/finance.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Script](docs/VIDEO_GUIDE.md#shot-10)

<!-- media:10-payment-idempotency -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><img src="docs/media/thumbnails/10-payment-idempotency.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4)
<!-- /media:10-payment-idempotency -->

<a name="demo-11"></a>

### 11 · Electricity billing

Enter a cumulative reading. The billing service computes usage and applies the tariff and multiplier for that month to the charge.

[`billing_service.py`](app/services/billing_service.py) · [`billing.py`](app/domain/billing.py) · [`finance.py`](app/web/finance.py) · [Script](docs/VIDEO_GUIDE.md#shot-11)

<!-- media:11-electricity -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><img src="docs/media/thumbnails/11-electricity.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4)
<!-- /media:11-electricity -->

<a name="demo-12"></a>

### 12 · Meters and readings

Register a meter and establish a baseline. Editing a reading validates adjacent values and updates the next interval.

[`directory.py`](app/web/directory.py) · [`reading_service.py`](app/services/reading_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-12)

<!-- media:12-meter-readings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><img src="docs/media/thumbnails/12-meter-readings.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4)
<!-- /media:12-meter-readings -->

<a name="demo-13"></a>

### 13 · Electricity review

If a reading has no eligible lease or several candidates, the operator gets a review notice. The measurement remains available for reconciliation.

[`billing_service.py`](app/services/billing_service.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Script](docs/VIDEO_GUIDE.md#shot-13)

<!-- media:13-electricity-review -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><img src="docs/media/thumbnails/13-electricity-review.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4) · [Additional reconciliation recording](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review-extra.mp4)
<!-- /media:13-electricity-review -->

</details>

<details>
<summary><strong>14–16 · Accounting</strong></summary>

<a name="demo-14"></a>

### 14 · Expenses

Record a repair for a chosen month. Manual items can repeat while automatic expenses are unique per landlord, category and month.

[`expense_service.py`](app/services/expense_service.py) · [`finance.py`](app/web/finance.py) · [Script](docs/VIDEO_GUIDE.md#shot-14)

<!-- media:14-expenses -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><img src="docs/media/thumbnails/14-expenses.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4)
<!-- /media:14-expenses -->

<a name="demo-15"></a>

### 15 · Standalone receipts

Record a receipt without assigning it to a tenant. It increases monthly income without changing lease balances.

[`finance.py`](app/web/finance.py) · [`report_service.py`](app/services/report_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-15)

<!-- media:15-standalone-receipts -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><img src="docs/media/thumbnails/15-standalone-receipts.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4)
<!-- /media:15-standalone-receipts -->

<a name="demo-16"></a>

### 16 · Adjustments and audit trail

Correct a charge or an expense with a reason. The same transaction records the old and new values and the operator when available.

[`payments.py`](app/web/payments.py) · [`adjustment_service.py`](app/services/adjustment_service.py) · [`test_expenses_adjustments.py`](tests/test_expenses_adjustments.py) · [Script](docs/VIDEO_GUIDE.md#shot-16)

<!-- media:16-financial-adjustments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><img src="docs/media/thumbnails/16-financial-adjustments.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4)
<!-- /media:16-financial-adjustments -->

</details>

<details>
<summary><strong>20–25 · Team and engineering workflows</strong></summary>

<a name="demo-20"></a>

### 20 · Staff tasks

Assign a task, set a deadline and complete selected items. The service records completion time and checks revisions during bulk updates.

[`tasks.py`](app/web/tasks.py) · [`task_service.py`](app/services/task_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-20)

<!-- media:20-task-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><img src="docs/media/thumbnails/20-task-management.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4)
<!-- /media:20-task-management -->

<a name="demo-21"></a>

### 21 · Reminders

Open a task from its reminder. Scheduled jobs enqueue notifications and the inbox links unread items back to their records.

[`jobs.py`](app/scheduler/jobs.py) · [`notification_service.py`](app/services/notification_service.py) · [`tasks.py`](app/web/tasks.py) · [Script](docs/VIDEO_GUIDE.md#shot-21)

<!-- media:21-notifications -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><img src="docs/media/thumbnails/21-notifications.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4)
<!-- /media:21-notifications -->

<a name="demo-22"></a>

### 22 · Financial settings

An administrator changes a tariff. The next calculation selects the latest observed version effective for the billing month.

[`settings.py`](app/web/settings.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Script](docs/VIDEO_GUIDE.md#shot-22)

<!-- media:22-financial-settings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><img src="docs/media/thumbnails/22-financial-settings.jpg" alt="Open or download video" width="240"></a>

[Open or download video](https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4)
<!-- /media:22-financial-settings -->

<a name="demo-23"></a>

### 23 · Access control

An accountant can view settings. An administrator can change them. The server checks the operator’s permissions again when saving.

[`access.py`](app/bot/access.py) · [`server.py`](app/web/server.py) · [`settings.py`](app/web/settings.py)

<a name="demo-24"></a>

### 24 · Concurrent editing

When two operators open the same tenant record, the first save updates its revision. Submitting the older form returns HTTP 409. The second operator can reload the record, review the first change and apply their edit.

[`revisions.py`](app/web/revisions.py) · [`directory.py`](app/web/directory.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py)

<a name="demo-25"></a>

### 25 · Engineering walkthrough

Regression tests run on PostgreSQL. A financial reconciliation checks charges, payments and allocations. In the benchmark with 500 synthetic records, two reports used 8 SQL queries instead of 2,007 and returned the same financial totals.

[`test_report_load.py`](tests/test_report_load.py) · [`check_finances.py`](app/scripts/check_finances.py) · [`tests.yml`](.github/workflows/tests.yml) · [Benchmark](docs/PERFORMANCE.md)

</details>

## Quick start

The [isolated demo](docs/DEMO.md) seeds synthetic records and reconciles balances without Telegram. A separate test bot is required for interactive sign-in.

For a fresh local installation, copy `.env.example` to a new `.env` and follow the [configuration guide](docs/DEPLOYMENT.md). Set the database credentials, a dedicated `BOT_TOKEN`, `ADMIN_IDS`, `WEB_ENABLED=true` and `PUBLIC_BASE_URL=http://127.0.0.1:8080`. Keep the loopback binding and disable test resets.

```bash
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
docker compose ps
```

Open `http://127.0.0.1:8080/app/` and request `/webkey` in the bot’s private chat. [Local setup](docs/LOCAL_SETUP.md) · [Upgrade and rollback](docs/DEPLOYMENT.md) · [Operations](docs/OPERATIONS.md)

## Testing

Prepare Python 3.11, a disposable PostgreSQL 16 instance and `TEST_DATABASE_URL` using the [test guide](docs/TESTING.md). Run `python -m pytest -q` to exercise domain calculations, competing transactions, schema migrations and HTTP requests. Run `python -m app.scripts.check_finances` separately with the intended application database configured.

**Operator guides** · [Inputs](docs/instructions/1_dannye_ot_buhgaltera.md) · [Initial entry](docs/instructions/2_pervichnyy_vvod.md) · [Monthly workflow](docs/instructions/3_ezhemesyachnaya_rabota.md) · [Corrections and reporting](docs/instructions/4_izmeneniya_i_otchety.md)

## Business Impact

Scheduled billing automates monthly charges, payment allocation reduces manual processing, and review notices simplify reconciliation.

| Portfolio | Value | Operations | Value |
| --- | --- | --- | --- |
| Total floor area | 10,000+ m² | Users | 5 |
| Units | 45+ | Financial transactions per month | 45+ |
| Tenants | 30+ | Time saved | ≈ 10 h/month |
| Leases | 30+ | In operation since | August 2026 |

**Estimated savings:** 45 financial transactions × 10 minutes of manual processing avoided + 30 leases × 5 minutes of monthly charge preparation avoided = 10 hours per month (approximately 120 hours per year). This is an assumption-based estimate, not measured working time.

## Author

GitHub · [mitanemita](https://github.com/mitanemita)

| Profile | Author details |
| --- | --- |
| Name | Dmitriy Dubrovskiy |
| Professional focus | Project Manager · Data Engineer |
| Commercial experience | 3+ years |
| Contact | Telegram: [@dmitriydubr](https://t.me/dmitriydubr) |
