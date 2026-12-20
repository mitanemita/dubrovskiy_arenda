# Локальный запуск на Windows и macOS

Есть два режима:

| Режим | Что запускается | Что нужно |
|---|---|---|
| **A. Полный (Docker)** — рекомендуется | PostgreSQL, бот с планировщиком — как на сервере | Git, Docker Desktop |
| **B. Разработка без Docker** | тесты, карта `karta.py`, при желании бот на своей БД | Git, Python 3.11, (PostgreSQL) |

> ⚠️ **Отдельный тестовый бот.** Если локально запустить бота с тем же `BOT_TOKEN`, что и на
> сервере, оба процесса будут бороться за сообщения (`TelegramConflictError`). Создайте у
> @BotFather второго бота для локальной работы и пропишите его токен в локальный `.env`.

---

## 1. Установка программ

### Windows 10/11

1. **Git** — https://git-scm.com/download/win, установка «Далее → Далее».
   При вопросе о переносах строк выберите *Checkout as-is, commit Unix-style* (`core.autocrlf=input`).
2. **Docker Desktop** (для режима A) — https://www.docker.com/products/docker-desktop/
   - при установке оставьте галочку **Use WSL 2**;
   - если попросит — выполните в PowerShell от администратора `wsl --install` и перезагрузитесь;
   - запустите Docker Desktop и дождитесь зелёного статуса *Engine running*.
3. **Python 3.11** (для режима B) — [установщик](https://www.python.org/downloads/release/python-3119/)
   (*Windows installer 64-bit*). На первом экране поставьте галочку **Add python.exe to PATH**.
   > Именно 3.11: на Python 3.13 библиотека `asyncpg==0.29` не устанавливается.
4. **Редактор** — VS Code (https://code.visualstudio.com/) или любой другой.
5. Проверка в PowerShell:
   ```powershell
   git --version
   docker --version
   docker compose version
   py -3.11 --version
   ```

### macOS (Intel и Apple Silicon)

1. **Homebrew** (если нет):
   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
2. **Git и Python 3.11**:
   ```bash
   brew install git python@3.11
   ```
3. **Docker Desktop** (для режима A) — https://www.docker.com/products/docker-desktop/
   (версия для *Apple chip* или *Intel chip*), запустить и дождаться *Engine running*.
4. Проверка:
   ```bash
   git --version && docker --version && docker compose version && python3.11 --version
   ```

---

## 2. Получение проекта

В новой директории загрузите согласованную ветку. Ниже показана база двух аудитов.

```bash
git clone --branch audit/production-reliability --single-branch https://github.com/mitanemita/dubrovskiy_arenda.git
cd dubrovskiy_arenda
git status --short --branch
git rev-parse --short HEAD
```

Если документация уже открыта в рабочей копии с этим кодом, повторное клонирование не требуется. Для съёмки перейдите к [одноразовому стенду](DEMO.md). Ветка с документацией может существовать только локально.

## 3. Режим A — всё в Docker

В новой локальной копии скопируйте `.env.example` в `.env`, не заменяя существующий файл. Заполните значения по [таблице](DEPLOYMENT.md#компоненты-и-настройки). Используйте отдельного бота, отдельную БД и уникальное имя проекта Compose. Для локального кабинета задайте `APP_ENV=test`, `ALLOW_TEST_RESET=false`, `WEB_ENABLED=true`, `KARTA_BIND=127.0.0.1` и `PUBLIC_BASE_URL=http://127.0.0.1:8080`.

```bash
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
docker compose ps -a
```

Миграции выполняет `migrate`, затем `bot` запускает bootstrap. Получите ключ через `/webkey` в личном чате и войдите по `http://127.0.0.1:8080/app/`. Без метаданных сборки версия в журнале может быть `unknown`. Для установки с явным SHA используйте [регламент](DEPLOYMENT.md#чистая-установка).

Локальные журналы доступны через `docker compose logs --tail 50 bot`. Для остановки приложения выполните `docker compose stop bot`. [Команды macOS](MAC_COMMANDS.md).

## 4. Режим B — без Docker (тесты, карта, разработка)

### Виртуальное окружение

Windows (PowerShell):
```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
```
Для запуска без активации используйте `.venv\Scripts\python.exe -m pip install -r requirements.txt` и аналогично вызывайте pytest через этот интерпретатор.

macOS:
```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

В активном виртуальном окружении установите зависимости.
```bash
python -m pip install -r requirements.txt
```

### Тесты на PostgreSQL

Запустите [временную базу для тестов](TESTING.md#запуск-с-нуля) и укажите её
адрес в `TEST_DATABASE_URL`. Тесты создают отдельные схемы и удаляют их после прогона.

### Бот на локальной машине (по желанию)
Нужен PostgreSQL, доступный на `localhost:5432` (сервис `db` из `docker-compose.yml` порт
наружу не публикует). Убедитесь, что настроены отдельная локальная база, `DB_HOST=localhost`, тестовый бот и параметры веб-кабинета из режима A. Проверьте отсутствие посторонней `DATABASE_URL`.
```bash
alembic upgrade head
```
```bash
python -m app.scripts.bootstrap
```
```bash
python -m app.bot.runner
```

---

## 5. Интерактивная карта базы локально

Откройте раздел **Карта** в веб-кабинете запущенного приложения. Площади и готовность редактируются в карточке помещения.

В Telegram доступны команды входа. Для просмотра карты нужен включённый веб-кабинет.

---

## 6. Частые проблемы

| Симптом | Причина / решение |
|---|---|
| `TelegramConflictError: terminated by other getUpdates request` | Тот же токен бота запущен на сервере — используйте тестового бота |
| `Failed building wheel for asyncpg` | Python 3.12/3.13 — поставьте 3.11 |
| Docker: `WSL 2 installation is incomplete` | PowerShell от администратора: `wsl --install`, перезагрузка |
| `password authentication failed` | Проверьте прежний пароль и настройки `.env`; смена переменной сама по себе не меняет пароль уже созданной БД. Не удаляйте том с данными. |
| Кракозябры в `.env` / названиях | Сохраните `.env` в кодировке UTF-8 |
