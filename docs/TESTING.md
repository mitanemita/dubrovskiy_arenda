# Testing & Quality

[Обзор](../README.md) · [Workflow Tests](../.github/workflows/tests.yml) · [Тесты](../tests/)

## Контрольные точки двух аудитов

| Версия | Пройдено | Что подтверждает журнал pytest |
| --- | ---: | --- |
| [`b706b41` до аудита](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/48623220558/job/149426827289) | 205 | 74,88 с, 6 предупреждений |
| [`f4767fb` после первого этапа](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49753522270/job/153270529580) | 223 | 97,49 с, прирост на 18 |
| [`174afa9` после второго этапа](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277/job/153312995915) | 238 | 110,34 с, ещё 15 |

Итого +33 успешно выполненных тестовых сценария. Параметризация влияет на число запусков. Время CI включает работу тестового окружения и не измеряет скорость отдельной операции.

В [итоговом запуске](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277) прошли три задания.

| Задание | Что выполнялось |
| --- | --- |
| [pytest](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277/job/153312995915) | Python 3.11, PostgreSQL 16, pytest, pip check, Ruff с группой F, синтаксис Bash, создание схемы, alembic check, bootstrap, проверка доступности, Docker build, ненулевой UID и отдельный запуск Compose для проверки сервисных команд |
| [dependencies](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277/job/153312995567) | pip-audit по requirements.txt |
| [security](https://github.com/mitanemita/dubrovskiy_arenda/actions/runs/49766153277/job/153312996052) | Проверка текущих и добавленных объектов Git, detect-secrets по baseline, проверка синтаксиса примера Nginx с временным сертификатом |

Workflow слушает pull request и push в `main`, `web-cabinet` и `audit/**`. Значок в README показывает состояние ветки аудита. Запуски выше относятся к исходным коммитам. Результат исходного workflow не удостоверяет новые материалы демостенда.

## Что покрывают тесты

| Область | Проверки |
| --- | --- |
| Чистые функции | [Округление](../tests/test_money.py), [сроки и формулы](../tests/test_billing.py), [разнос, остаток, статус](../tests/test_allocation.py) |
| Реальная СУБД | [Фикстуры](../tests/conftest.py) выделяют случайную схему PostgreSQL, задают search_path и UTC, затем удаляют только тестовую схему. Обычная фикстура создаёт таблицы по метаданным, миграционные тесты используют Alembic. |
| Финансовые операции | [Две транзакции, откат, перенос срока, неизвестные тарифы и сверка](../tests/test_payment_flow.py), [переплаты](../tests/test_income_receipts.py), [история корректировок](../tests/test_expenses_adjustments.py) |
| Миграции | [Переход с 0022 и 0025, отказ при дублях, защита истории](../tests/test_finance_migration.py), [данные помещений на старых ревизиях](../tests/test_map_details_migration.py) |
| Вход и HTTP | [Права и личный чат](../tests/test_access.py), [сессии и доверие прокси](../tests/test_web_auth.py), [формы, повторы, гонка за внешний ID, конфликт версий](../tests/test_web_cabinet.py) |
| Расписание и запуск | [Параллельное восстановление и обрыв](../tests/test_scheduler_jobs.py), [пробы и жизненный цикл](../tests/test_operations.py), [защита обновления](../tests/test_deploy_guard.py) |
| Стоимость отчёта | [Контроль числа запросов и сумм](../tests/test_report_load.py) · [Методика](PERFORMANCE.md) |

На втором этапе отдельно проверено восстановление резервной копии на синтетической базе. Это самостоятельная проверка из материалов аудита. В workflow нет шага восстановления архива. Не делаем выводов о рабочей базе или сервере. HTTP-тесты не запускают полноценный браузерный E2E-сценарий. Показатели покрытия, полная проверка типов и результаты конкурентной нагрузки не заявлены.

## Запуск с нуля

Из корня чистой рабочей копии в Bash. Нужны Python 3.11, Docker и свободный локальный порт 55432. Используйте отдельную оболочку без служебных переменных рабочего окружения. Если контейнер с таким именем уже есть, остановитесь и выясните его назначение.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
docker run -d --rm --name arenda-tests -p 127.0.0.1:55432:5432 \
  -e POSTGRES_USER=arenda_test -e POSTGRES_DB=arenda_test \
  -e POSTGRES_PASSWORD postgres:16-alpine
docker exec arenda-tests pg_isready -h 127.0.0.1 -U arenda_test -d arenda_test
```

Дождитесь `accepting connections`, при необходимости повторите только последнюю команду. Фикстура проверяет драйвер, поэтому выбор безопасного адреса остаётся за оператором.

```bash
export TEST_DATABASE_URL="postgresql+asyncpg://arenda_test:${POSTGRES_PASSWORD}@127.0.0.1:55432/arenda_test"
python -m pytest -q
python -m pip check
bash -n deploy.sh
```

До выключения базы можно выполнить [замеры](PERFORMANCE.md) и отдельно проверить миграции на чистой схеме. `TEST_DATABASE_URL` выбирает БД для pytest. CLI приложения и Alembic читают `DATABASE_URL`. Ограничьте её область подоболочкой.

```bash
(
  set -e
  export DATABASE_URL="${TEST_DATABASE_URL:?}" APP_ENV=test ALLOW_TEST_RESET=false WEB_ENABLED=false
  alembic upgrade head
  alembic check
  python -m app.scripts.bootstrap
  python -m app.scripts.healthcheck
  python -m app.scripts.check_finances
)
```

В чистой копии оставьте `WEB_ENABLED=false` для этой проверки БД. [Сверка](../app/scripts/check_finances.py) использует транзакцию REPEATABLE READ, READ ONLY и печатает только счётчики. Успех — все 11 нулевые. Код 1 при ненулевом результате требует расследования по [инструкции](OPERATIONS.md). Команда ничего не исправляет.

### Как читать 11 счётчиков

| Ключи вывода | Что проверить при ненулевом значении |
| --- | --- |
| `duplicate_charges`, `duplicate_expenses` | Повтор аренды, света или пени за месяц, повтор автоматического расхода той же категории |
| `charge_balance`, `payment_balance` | Разницу между оплаченной частью и долями, превышение платежа или доли у неподтверждённой либо отклонённой операции |
| `cross_lease`, `cross_owner` | Разные договоры по сторонам распределения, разные владельцы арендатора и помещения |
| `invalid_money`, `non_monthly_period` | Недопустимые суммы, месяц начисления или автоматического расхода с датой, отличной от первого числа |
| `invalid_reading`, `shared_meter_periods` | Нарушенную последовательность или разность показаний, пересечение договоров в месяце одного помещения |
| `adjustment_scope` | Отсутствие исправляемой записи либо несовпадение её владельца с владельцем корректировки |

Ненулевой счётчик показывает число групп или записей по правилам конкретного запроса. Например, смена арендатора в середине месяца может потребовать ручного распределения показаний даже при правильных исходных данных.

## Проверки качества

Запускайте проверки инструментами из отдельного окружения. `BASE_SHA` — известный коммит до проверяемых изменений, доступный в локальной истории. Команды для сканирования не выводят совпадения публично.

```bash
python -m pip install ruff==0.17.7 pip-audit detect-secrets==1.5.0
ruff check app alembic tests --select F
pip-audit -r requirements.txt
python ops/check_secrets.py "${BASE_SHA:?}"
git ls-files -z | xargs -0 detect-secrets-hook --baseline .secrets.baseline >/dev/null 2>&1
```

Проверяйте код возврата каждой команды. Аудит зависимостей зависит от актуальных данных на момент запуска. Пример сборки без запуска рабочего бота и завершение работы с временной БД после всех тестов и замеров.

```bash
docker build -t arenda-ci .
docker run --rm arenda-ci python -c "import os, app.bot.runner; assert os.geteuid() != 0"
docker stop arenda-tests
unset POSTGRES_PASSWORD TEST_DATABASE_URL
```

В CI отдельный smoke test создаёт тестовый `.env` в одноразовой рабочей копии. Изучите шаг `Smoke test Compose with isolated PostgreSQL` в [workflow](../.github/workflows/tests.yml). Не перезаписывайте локальную конфигурацию этим шагом.
