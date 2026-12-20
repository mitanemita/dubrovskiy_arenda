<!-- Автор: Дубровский Дмитрий · Telegram: @dmitriydubr -->
<!-- AUTHOR-SIG-ENC:U2FsdGVkX1+MQGrz3z2dgEzRs5kx/M605iZnT5budH3EXLH0+hs4JCof1I8HUf8fopp/rgnt+jbFhiW+Evi47NytdxJsvwvpTg4QOLxnppz0Zj8t29zYOE/Ip1ZmSCreiz/CC4dB9dVCMdI48HD+2g== -->

<p align="center">
  <a href="README.md">Русский</a> · <strong>English</strong>
</p>

<p align="center">
  <img src="docs/media/cards/hero.jpg" alt="Property map, keys and payment split" width="880">
</p>

<h1 align="center">Dubrovskiy Arenda</h1>

<p align="center">
  <strong>Commercial real estate management and financial automation</strong><br>
  A web cabinet for units, leases, payments, the site map and team tasks.
</p>

<p align="center">
  <a href="https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml?query=branch%3Amain"><img src="https://github.com/mitanemita/dubrovskiy_arenda/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests · main"></a>
  <img src="https://img.shields.io/badge/Python-3.11-326a9c" alt="Python 3.11">
  <img src="https://img.shields.io/badge/PostgreSQL-16-365d78" alt="PostgreSQL 16">
  <img src="https://img.shields.io/badge/SQLAlchemy-2_async-8b4744" alt="SQLAlchemy 2 async">
  <img src="https://img.shields.io/badge/Docker-Compose-167990" alt="Docker Compose">
</p>

<p align="center">
  <a href="#demo">Demo</a> ·
  <a href="#interactive-map">Map</a> ·
  <a href="#results">Results</a><br>
  <a href="#features">Features</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#modules">Modules</a><br>
  <a href="#quick-start">Quick start</a> ·
  <a href="#business-impact">Impact</a> ·
  <a href="#author">Author</a>
</p>

> **In development:** automated intake of payment receipts through n8n.

Several operators of one landlord run the site in a single cabinet. Telegram issues a sign-in key. A payment is stored once: allocations link it to charges, a partial payment leaves a visible balance, and unallocated funds enter the monthly total separately.

<table>
<tr>
<td align="center" width="50%"><strong>10,000+ m²</strong><br><sub>site area</sub></td>
<td align="center" width="50%"><strong>45+ units</strong><br><sub>30+ leases</sub></td>
</tr>
<tr>
<td align="center" width="50%"><strong>≈ 35 h/month</strong><br><sub>estimated time saved</sub></td>
<td align="center" width="50%"><strong>since August 2026</strong><br><sub>in operation</sub></td>
</tr>
</table>

<a name="demo"></a>

## Demo gallery

Click a card to open the screen recording.

<p align="center">
<!-- media:00-project-overview -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><img src="docs/media/cards/00-project-overview.jpg" alt="Watch “Project walkthrough”" width="220"></a>
<!-- /media:00-project-overview -->
<br><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4">00 · Project walkthrough</a></strong>
</p>

### Dashboard and leases

<table>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:01-authorization -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><img src="docs/media/cards/01-authorization.jpg" alt="Watch “Telegram sign-in”" width="112"></a>
<!-- /media:01-authorization -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4">01 · Telegram sign-in</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:02-dashboard -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><img src="docs/media/cards/02-dashboard.jpg" alt="Watch “Dashboard and deadlines”" width="112"></a>
<!-- /media:02-dashboard -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4">02 · Dashboard and deadlines</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:03-premises -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><img src="docs/media/cards/03-premises.jpg" alt="Watch “Units and occupancy”" width="112"></a>
<!-- /media:03-premises -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4">03 · Units and occupancy</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:04-tenants -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><img src="docs/media/cards/04-tenants.jpg" alt="Watch “Tenant records”" width="112"></a>
<!-- /media:04-tenants -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4">04 · Tenant records</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:05-lease-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><img src="docs/media/cards/05-lease-management.jpg" alt="Watch “Lease management”" width="112"></a>
<!-- /media:05-lease-management -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4">05 · Lease management</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:06-lease-lifecycle -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><img src="docs/media/cards/06-lease-lifecycle.jpg" alt="Watch “Lease lifecycle”" width="112"></a>
<!-- /media:06-lease-lifecycle -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4">06 · Lease lifecycle</a></strong></sub>
</td>
</tr>
</table>

### Billing, payments and meters

<table>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:08-payment-allocation -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><img src="docs/media/cards/08-payment-allocation.jpg" alt="Watch “Payment allocation”" width="112"></a>
<!-- /media:08-payment-allocation -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4">08 · Payment allocation</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:09-partial-payments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><img src="docs/media/cards/09-partial-payments.jpg" alt="Watch “Partial payments and excess funds”" width="112"></a>
<!-- /media:09-partial-payments -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4">09 · Partial payments and excess funds</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:10-payment-idempotency -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><img src="docs/media/cards/10-payment-idempotency.jpg" alt="Watch “Duplicate prevention”" width="112"></a>
<!-- /media:10-payment-idempotency -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4">10 · Duplicate prevention</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:11-electricity -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><img src="docs/media/cards/11-electricity.jpg" alt="Watch “Electricity billing”" width="112"></a>
<!-- /media:11-electricity -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4">11 · Electricity billing</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:12-meter-readings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><img src="docs/media/cards/12-meter-readings.jpg" alt="Watch “Meters and readings”" width="112"></a>
<!-- /media:12-meter-readings -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4">12 · Meters and readings</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:13-electricity-review -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><img src="docs/media/cards/13-electricity-review.jpg" alt="Watch “Electricity review”" width="112"></a>
<!-- /media:13-electricity-review -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4">13 · Electricity review</a></strong></sub>
</td>
</tr>
</table>

### Expenses, map and management

<table>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:14-expenses -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><img src="docs/media/cards/14-expenses.jpg" alt="Watch “Expenses”" width="112"></a>
<!-- /media:14-expenses -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4">14 · Expenses</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:15-standalone-receipts -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><img src="docs/media/cards/15-standalone-receipts.jpg" alt="Watch “Standalone receipts”" width="112"></a>
<!-- /media:15-standalone-receipts -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4">15 · Standalone receipts</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:16-financial-adjustments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><img src="docs/media/cards/16-financial-adjustments.jpg" alt="Watch “Adjustments and audit trail”" width="112"></a>
<!-- /media:16-financial-adjustments -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4">16 · Adjustments and audit trail</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:18-interactive-map -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><img src="docs/media/cards/18-interactive-map.jpg" alt="Watch “Interactive property map”" width="112"></a>
<!-- /media:18-interactive-map -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4">18 · Interactive property map</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:19-technical-floor-plans -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><img src="docs/media/cards/19-technical-floor-plans.jpg" alt="Watch “Floor plans and contours”" width="112"></a>
<!-- /media:19-technical-floor-plans -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4">19 · Floor plans and contours</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:20-task-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><img src="docs/media/cards/20-task-management.jpg" alt="Watch “Staff tasks”" width="112"></a>
<!-- /media:20-task-management -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4">20 · Staff tasks</a></strong></sub>
</td>
</tr>
<tr>
<td align="center" width="50%" valign="top">
<!-- media:21-notifications -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><img src="docs/media/cards/21-notifications.jpg" alt="Watch “Reminders”" width="112"></a>
<!-- /media:21-notifications -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4">21 · Reminders</a></strong></sub>
</td>
<td align="center" width="50%" valign="top">
<!-- media:22-financial-settings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><img src="docs/media/cards/22-financial-settings.jpg" alt="Watch “Financial settings”" width="112"></a>
<!-- /media:22-financial-settings -->
<br><sub><strong><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4">22 · Financial settings</a></strong></sub>
</td>
</tr>
</table>

<a name="interactive-map"></a>

## Interactive property map

On the site plan an operator selects a room and sees its number, area, condition and utilities. A building section groups rooms for the lease: the tenant and rent belong to the contract, while area and condition belong to the individual room. Several contours can share one section, then be split again, or the section label can be cleared while the room stays on the plan.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`server.py`](app/web/server.py)

<a name="demo-18"></a>

### 18 · Interactive property map

<p align="left">
<!-- media:18-interactive-map -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><img src="docs/media/cards/18-interactive-map.jpg" alt="Watch “Interactive property map”" width="144"></a>
<!-- /media:18-interactive-map -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/18-interactive-map.mp4"><strong>Watch video</strong></a>
</p>

Compare a room’s status with rent for the entire section. The full plan shows floors, the selected room and its details.

[`server.py`](app/web/server.py) · [`karta_service.py`](app/services/karta_service.py) · [`test_karta_report.py`](tests/test_karta_report.py) · [Script](docs/VIDEO_GUIDE.md#shot-18)

<a name="demo-19"></a>

### 19 · Floor plans and contours

<p align="left">
<!-- media:19-technical-floor-plans -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><img src="docs/media/cards/19-technical-floor-plans.jpg" alt="Watch “Floor plans and contours”" width="144"></a>
<!-- /media:19-technical-floor-plans -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/19-technical-floor-plans.mp4"><strong>Watch video</strong></a>
</p>

Edit a room’s condition and utilities directly on the floor plan. Group rooms under one section, split them again or clear the section label.

[`technical.html`](app/karta/technical.html) · [`karta_service.py`](app/services/karta_service.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Script](docs/VIDEO_GUIDE.md#shot-19)


## Results

- **PostgreSQL 16 regression suite.** 205 → 223 → **238 passing tests**, 33 more across two audit stages
  [Three CI runs](docs/TESTING.md)

- **Two reports on 500 synthetic records.** **2,007 → 8 SQL statements** (−99.6%), 920.61 → 253.07 ms (3.64× faster), matching financial results
  [Stage one](docs/PERFORMANCE.md)

- **Data integrity.** 27 sequential migrations and 11 read-only financial checks
  [Schema](docs/DATABASE.md) · [Checks](app/scripts/check_finances.py)

- **Build and quality gates.** **3 of 3** jobs passed, including a Docker build and non-root UID check
  [CI at `174afa9`](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277)

The badge follows `main`. Metrics refer to the audit milestones above. The restore exercise used a synthetic database. Detailed guides and the operator interface are in Russian.

### Performance & SQL Optimization

The reporting service fetches charges in batches and aggregates usage and bill totals independently per unit. In a **separate second series** on temporary PostgreSQL with `fsync=off`, the two calls took 795.67 ms for 500 leases and 2,136.64 ms for 5,000. Both executed eight statements. These are single samples without concurrent traffic. [Method and commands](docs/PERFORMANCE.md) · [Query budget test](tests/test_report_load.py)

<a name="demo-00"></a>

### 00 · Project walkthrough

<p align="left">
<!-- media:00-project-overview -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><img src="docs/media/cards/00-project-overview.jpg" alt="Watch “Project walkthrough”" width="144"></a>
<!-- /media:00-project-overview -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/00-project-overview.mp4"><strong>Watch video</strong></a>
</p>

Follow one unit through a lease, a charge, a payment allocation and the month-end balance. The dashboard and the detailed report use the same reporting service.

[`server.py`](app/web/server.py) · [`report_service.py`](app/services/report_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-00)


## Features

- **See the site on the map:** Floor plan, room card, building section, lease and rent
- **Lease available space:** Filter vacancies, lease a building section, track expiry, retain move-out history
- **Close a month:** Bill rent and electricity, optionally assess late fees, track recurring costs, manual expenses and standalone receipts
- **Explain a discrepancy:** Inspect outstanding balances, review meter readings and payment splits, document amount corrections
- **Coordinate work:** Assign tasks, track due dates and reminders, reject stale edits

## Architecture

A Python modular monolith runs aiogram, aiohttp and APScheduler in the `bot` process. Services delegate calculations to pure domain functions and persist changes with SQLAlchemy Async and asyncpg. Compose starts PostgreSQL 16, runs Alembic and then starts the application. [Components, boundaries and scaling limits](docs/ARCHITECTURE.md)

**Payment flow:**

1. The operator selects the month in the web cabinet.
2. The database locks the lease and claims the form.
3. The service checks the balance, locks charges and records allocations.
4. The transaction is committed and the cabinet shows updated balances.

<details>
<summary><strong>Sequence diagram</strong></summary>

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

</details>

### Data model

A `Lease` connects a `Tenant` to `Premises`. A `PaymentAllocation` links each portion of a `Payment` to its `Charge`. Meter readings follow the physical unit even when tenants change. [ER diagrams, keys and constraints](docs/DATABASE.md) · [Models](app/db/models.py)

### Engineering Highlights

- **Concurrent payments.** The handler locks the lease and rechecks balances while holding row locks. A rollback also releases the form claim.
- **Retries.** A signed nonce covers one submission. An optional bank reference identifies the same transfer across forms. Without it, two identical manual receipts may both succeed.
- **Historical terms.** Calculations use terms effective in the billing month. Unknown historical rates require operator review.
- **Scheduler recovery.** One pass processes up to three months, committing each month and its checkpoint together. Without a checkpoint, recovery starts in the current month.

[Eight decisions with code and tests](docs/ENGINEERING.md) · [Access and data protection](docs/SECURITY.md)

## Modules

Detailed walkthroughs. Tap a preview or its link to open the recording. [Recording scripts](docs/VIDEO_GUIDE.md) · [Checklist and paths](docs/VIDEO_CHECKLIST.md)

<details>
<summary><strong>01–06 · Dashboard and leases</strong></summary>

<a name="demo-01"></a>

### 01 · Telegram sign-in

<p align="left">
<!-- media:01-authorization -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><img src="docs/media/cards/01-authorization.jpg" alt="Watch “Telegram sign-in”" width="144"></a>
<!-- /media:01-authorization -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/01-authorization.mp4"><strong>Watch video</strong></a>
</p>

An operator requests a single-use key in a private chat. PostgreSQL stores digests and a successful sign-in replaces the previous session.

[`runner.py`](app/bot/runner.py) · [`keys.py`](app/web/keys.py) · [`auth.py`](app/web/auth.py) · [Script](docs/VIDEO_GUIDE.md#shot-01)

<a name="demo-02"></a>

### 02 · Dashboard and deadlines

<p align="left">
<!-- media:02-dashboard -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><img src="docs/media/cards/02-dashboard.jpg" alt="Watch “Dashboard and deadlines”" width="144"></a>
<!-- /media:02-dashboard -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/02-dashboard.mp4"><strong>Watch video</strong></a>
</p>

The operator sees receipts, expenses, electricity charges and outstanding debt. The expiry query links upcoming deadlines to lease records.

[`server.py`](app/web/server.py) · [`directory_service.py`](app/services/directory_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-02)

<a name="demo-03"></a>

### 03 · Units and occupancy

<p align="left">
<!-- media:03-premises -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><img src="docs/media/cards/03-premises.jpg" alt="Watch “Units and occupancy”" width="144"></a>
<!-- /media:03-premises -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/03-premises.mp4"><strong>Watch video</strong></a>
</p>

Create a unit and filter vacancies. Occupancy combines active leases, room groupings and the stored occupancy flag.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-03)

<a name="demo-04"></a>

### 04 · Tenant records

<p align="left">
<!-- media:04-tenants -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><img src="docs/media/cards/04-tenants.jpg" alt="Watch “Tenant records”" width="144"></a>
<!-- /media:04-tenants -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/04-tenants.mp4"><strong>Watch video</strong></a>
</p>

Reuse one tenant across multiple leases. The directory validates identifier format and scopes record lookups to the landlord.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-04)

<a name="demo-05"></a>

### 05 · Lease management

<p align="left">
<!-- media:05-lease-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><img src="docs/media/cards/05-lease-management.jpg" alt="Watch “Lease management”" width="144"></a>
<!-- /media:05-lease-management -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/05-lease-management.mp4"><strong>Watch video</strong></a>
</p>

Bind a tenant to a building section and set rent, term and due day. The service updates occupancy and records the financial terms.

[`directory.py`](app/web/directory.py) · [`directory_service.py`](app/services/directory_service.py) · [`terms.py`](app/services/terms.py) · [Script](docs/VIDEO_GUIDE.md#shot-05)

<a name="demo-06"></a>

### 06 · Lease lifecycle

<p align="left">
<!-- media:06-lease-lifecycle -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><img src="docs/media/cards/06-lease-lifecycle.jpg" alt="Watch “Lease lifecycle”" width="144"></a>
<!-- /media:06-lease-lifecycle -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/06-lease-lifecycle.mp4"><strong>Watch video</strong></a>
</p>

Extend a term or record a move-out. Ended leases move to history while their charges and payments remain accessible.

[`directory_service.py`](app/services/directory_service.py) · [`directory.py`](app/web/directory.py) · [Script](docs/VIDEO_GUIDE.md#shot-06)


</details>

<details>
<summary><strong>08–13 · Billing, payments and meters</strong></summary>

<a name="demo-08"></a>

### 08 · Payment allocation

<p align="left">
<!-- media:08-payment-allocation -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><img src="docs/media/cards/08-payment-allocation.jpg" alt="Watch “Payment allocation”" width="144"></a>
<!-- /media:08-payment-allocation -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/08-payment-allocation.mp4"><strong>Watch video</strong></a>
</p>

Settle rent and electricity in one monthly payment. For an unrestricted receipt the allocator covers older balances first and persists each split.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`allocation.py`](app/domain/allocation.py) · [Script](docs/VIDEO_GUIDE.md#shot-08)

<a name="demo-09"></a>

### 09 · Partial payments and excess funds

<p align="left">
<!-- media:09-partial-payments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><img src="docs/media/cards/09-partial-payments.jpg" alt="Watch “Partial payments and excess funds”" width="144"></a>
<!-- /media:09-partial-payments -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/09-partial-payments.mp4"><strong>Watch video</strong></a>
</p>

Collecting RUB 20,000 against RUB 50,000 leaves RUB 30,000 due. Excess from an unrestricted payment stays separate from the allocated amount.

[`payments.py`](app/web/payments.py) · [`payment_service.py`](app/services/payment_service.py) · [`report_service.py`](app/services/report_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-09)

<a name="demo-10"></a>

### 10 · Duplicate prevention

<p align="left">
<!-- media:10-payment-idempotency -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><img src="docs/media/cards/10-payment-idempotency.jpg" alt="Watch “Duplicate prevention”" width="144"></a>
<!-- /media:10-payment-idempotency -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/10-payment-idempotency.mp4"><strong>Watch video</strong></a>
</p>

Retry a receipt in a new form with the same external ID. A unique digest protects the receipt while a signed single-use nonce protects the form.

[`auth.py`](app/web/auth.py) · [`finance.py`](app/web/finance.py) · [`test_web_cabinet.py`](tests/test_web_cabinet.py) · [Script](docs/VIDEO_GUIDE.md#shot-10)

<a name="demo-11"></a>

### 11 · Electricity billing

<p align="left">
<!-- media:11-electricity -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><img src="docs/media/cards/11-electricity.jpg" alt="Watch “Electricity billing”" width="144"></a>
<!-- /media:11-electricity -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/11-electricity.mp4"><strong>Watch video</strong></a>
</p>

Enter a cumulative reading. The billing service computes usage and applies the tariff and multiplier for that month to the charge.

[`billing_service.py`](app/services/billing_service.py) · [`billing.py`](app/domain/billing.py) · [`finance.py`](app/web/finance.py) · [Script](docs/VIDEO_GUIDE.md#shot-11)

<a name="demo-12"></a>

### 12 · Meters and readings

<p align="left">
<!-- media:12-meter-readings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><img src="docs/media/cards/12-meter-readings.jpg" alt="Watch “Meters and readings”" width="144"></a>
<!-- /media:12-meter-readings -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/12-meter-readings.mp4"><strong>Watch video</strong></a>
</p>

Register a meter and establish a baseline. Editing a reading validates adjacent values and updates the next interval.

[`directory.py`](app/web/directory.py) · [`reading_service.py`](app/services/reading_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-12)

<a name="demo-13"></a>

### 13 · Electricity review

<p align="left">
<!-- media:13-electricity-review -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><img src="docs/media/cards/13-electricity-review.jpg" alt="Watch “Electricity review”" width="144"></a>
<!-- /media:13-electricity-review -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review.mp4"><strong>Watch video</strong></a><br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/13-electricity-review-extra.mp4">Additional reconciliation recording</a>
</p>

If a reading has no eligible lease or several candidates, the operator gets a review notice. The measurement remains available for reconciliation.

[`billing_service.py`](app/services/billing_service.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Script](docs/VIDEO_GUIDE.md#shot-13)


</details>

<details>
<summary><strong>14–16 · Accounting</strong></summary>

<a name="demo-14"></a>

### 14 · Expenses

<p align="left">
<!-- media:14-expenses -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><img src="docs/media/cards/14-expenses.jpg" alt="Watch “Expenses”" width="144"></a>
<!-- /media:14-expenses -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/14-expenses.mp4"><strong>Watch video</strong></a>
</p>

Record a repair for a chosen month. Manual items can repeat while automatic expenses are unique per landlord, category and month.

[`expense_service.py`](app/services/expense_service.py) · [`finance.py`](app/web/finance.py) · [Script](docs/VIDEO_GUIDE.md#shot-14)

<a name="demo-15"></a>

### 15 · Standalone receipts

<p align="left">
<!-- media:15-standalone-receipts -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><img src="docs/media/cards/15-standalone-receipts.jpg" alt="Watch “Standalone receipts”" width="144"></a>
<!-- /media:15-standalone-receipts -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/15-standalone-receipts.mp4"><strong>Watch video</strong></a>
</p>

Record a receipt without assigning it to a tenant. It increases monthly income without changing lease balances.

[`finance.py`](app/web/finance.py) · [`report_service.py`](app/services/report_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-15)

<a name="demo-16"></a>

### 16 · Adjustments and audit trail

<p align="left">
<!-- media:16-financial-adjustments -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><img src="docs/media/cards/16-financial-adjustments.jpg" alt="Watch “Adjustments and audit trail”" width="144"></a>
<!-- /media:16-financial-adjustments -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/16-financial-adjustments.mp4"><strong>Watch video</strong></a>
</p>

Correct a charge or an expense with a reason. The same transaction records the old and new values and the operator when available.

[`payments.py`](app/web/payments.py) · [`adjustment_service.py`](app/services/adjustment_service.py) · [`test_expenses_adjustments.py`](tests/test_expenses_adjustments.py) · [Script](docs/VIDEO_GUIDE.md#shot-16)


</details>

<details>
<summary><strong>20–25 · Team and engineering workflows</strong></summary>

<a name="demo-20"></a>

### 20 · Staff tasks

<p align="left">
<!-- media:20-task-management -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><img src="docs/media/cards/20-task-management.jpg" alt="Watch “Staff tasks”" width="144"></a>
<!-- /media:20-task-management -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/20-task-management.mp4"><strong>Watch video</strong></a>
</p>

Assign a task, set a deadline and complete selected items. The service records completion time and checks revisions during bulk updates.

[`tasks.py`](app/web/tasks.py) · [`task_service.py`](app/services/task_service.py) · [Script](docs/VIDEO_GUIDE.md#shot-20)

<a name="demo-21"></a>

### 21 · Reminders

<p align="left">
<!-- media:21-notifications -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><img src="docs/media/cards/21-notifications.jpg" alt="Watch “Reminders”" width="144"></a>
<!-- /media:21-notifications -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/21-notifications.mp4"><strong>Watch video</strong></a>
</p>

Open a task from its reminder. Scheduled jobs enqueue notifications and the inbox links unread items back to their records.

[`jobs.py`](app/scheduler/jobs.py) · [`notification_service.py`](app/services/notification_service.py) · [`tasks.py`](app/web/tasks.py) · [Script](docs/VIDEO_GUIDE.md#shot-21)

<a name="demo-22"></a>

### 22 · Financial settings

<p align="left">
<!-- media:22-financial-settings -->
<a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><img src="docs/media/cards/22-financial-settings.jpg" alt="Watch “Financial settings”" width="144"></a>
<!-- /media:22-financial-settings -->
<br><a href="https://github.com/mitanemita/dubrovskiy_arenda/releases/download/demo-videos-2026-12-20/22-financial-settings.mp4"><strong>Watch video</strong></a>
</p>

An administrator changes a tariff. The next calculation selects the latest observed version effective for the billing month.

[`settings.py`](app/web/settings.py) · [`terms.py`](app/services/terms.py) · [`test_payment_flow.py`](tests/test_payment_flow.py) · [Script](docs/VIDEO_GUIDE.md#shot-22)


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

The cabinet closes the month end to end: map and occupancy, leases, rent, electricity, penalties, payments, expenses, arrears, reconciliation, tasks and reminders. The estimate below covers every operating function.

- **Total floor area:** 10,000+ m²
- **Users:** 5
- **Units:** 45+
- **Financial transactions per month:** 45+
- **Tenants:** 30+
- **Time saved:** ≈ 35 h/month
- **Leases:** 30+
- **In operation since:** August 2026

**Estimated savings:** the sum of function-level savings = 2,100 minutes = 35 hours per month (approximately 420 hours per year).

<details>
<summary><strong>Detailed savings calculation</strong></summary>

- **Scheduled rent charges:** 30 leases × 8 min = 240 min
- **Electricity from meter readings:** 30 leases × 10 min = 300 min
- **Penalties and overdue balances:** 30 leases × 4 min = 120 min
- **Payment allocation:** 45 transactions × 8 min = 360 min
- **Partial payments and overpayments:** 15 cases × 6 min = 90 min
- **Arrears and monthly report:** 1 summary × 180 min = 180 min
- **Meters, readings and checks:** 45 units × 4 min = 180 min
- **Expenses, including recurring ones:** 12 entries × 5 min = 60 min
- **Receipts without a lease:** 8 entries × 5 min = 40 min
- **Map, floor plans and occupancy:** 20 lookups × 6 min = 120 min
- **Lease terms and history:** 30 leases × 3 min = 90 min
- **Tasks and reminders:** 20 tasks × 5 min = 100 min
- **Adjustments and audit trail:** 10 corrections × 8 min = 80 min
- **Manual meter reconciliation:** 5 cases × 12 min = 60 min
- **Sign-in, permissions and version checks:** 5 operators × 16 min = 80 min

**Total** · **2,100 min** · **35 h/month**

</details>

This is an assumption-based estimate from the published portfolio scale, not measured working time.

## Author

<p align="center">
  <strong>Dmitriy Dubrovskiy</strong><br>
  Project Manager · Data Engineer · 3+ years of commercial experience<br>
  GitHub · <a href="https://github.com/mitanemita">mitanemita</a> ·
  Telegram · <a href="https://t.me/dmitriydubr">@dmitriydubr</a>
</p>
