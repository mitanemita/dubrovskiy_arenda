#!/usr/bin/env bash
# Обновление до самой свежей версии и перезапуск (сервер и Mac).
#
#   ./deploy.sh — все сервисы (db, migrate, bot); лишние старые контейнеры (api, n8n) останавливаются
#
# Всегда берёт ветку main с GitHub (другую — DEPLOY_BRANCH=имя ./deploy.sh),
# пересобирает образы с номером версии и проверяет, что запущен именно этот коммит.
# .env и база данных не трогаются.
set -euo pipefail

cd "$(dirname "$0")"
BRANCH="${DEPLOY_BRANCH:-main}"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\n\033[31m❌ %s\033[0m\n' "$*" >&2; exit 1; }

command -v docker >/dev/null || die "Docker не установлен."
docker info >/dev/null 2>&1 || die "Docker не запущен (на Mac: open -a Docker, подождать и повторить)."
[ -f .env ] || die "Нет файла .env. Восстановите настройки окружения на сервере."

say "Скачиваю обновления с GitHub (ветка $BRANCH)"
git fetch origin --prune

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  git status --short --untracked-files=no
  die "В папке есть изменённые файлы (выше). Сохраните их или отмените: git stash"
fi

# Не переключаем текущую рабочую копию или запущенный бот на историю, которая
# не содержит их изменений: main может отставать от другой рабочей ветки.
target="origin/$BRANCH"
git rev-parse --verify "$target^{commit}" >/dev/null 2>&1 || die "Ветка $target не найдена."
git merge-base --is-ancestor HEAD "$target" \
  || die "Ветка $target не содержит текущий коммит $(git rev-parse --short HEAD). Проверьте актуальную ветку и объедините изменения перед обновлением."

running_services="$(docker compose ps --status running --services)" \
  || die "Не удалось проверить запущенные сервисы. Обновление остановлено."
if printf '%s\n' "$running_services" | grep -qx bot; then
  running_commit="$(docker compose exec -T bot python -c 'from app.version import build_info; print(build_info()["commit"])' 2>/dev/null | tr -d '\r\n')" \
    || die "Не удалось определить версию запущенного бота. Обновление остановлено."
  if [[ ! "$running_commit" =~ ^[0-9a-fA-F]{7,40}$ ]] || \
     ! git rev-parse --verify "$running_commit^{commit}" >/dev/null 2>&1; then
    die "Коммит запущенного бота неизвестен в Git ($running_commit). Уточните его версию и найдите исходную ветку перед обновлением."
  fi
  git merge-base --is-ancestor "$running_commit" "$target" \
    || die "Ветка $target не содержит коммит запущенного бота $running_commit. Объедините актуальные изменения перед обновлением."
fi

current="$(git rev-parse --abbrev-ref HEAD)"
if [ "$current" != "$BRANCH" ]; then
  say "Переключаюсь с ветки «$current» на «$BRANCH»"
  if git show-ref --verify --quiet "refs/heads/$BRANCH"; then
    git checkout "$BRANCH"
  else
    git checkout -b "$BRANCH" --track "origin/$BRANCH"
  fi
fi
git merge --ff-only "origin/$BRANCH" \
  || die "Локальная ветка $BRANCH разошлась с GitHub. Проверьте историю и сохраните изменения перед обновлением."

GIT_COMMIT="$(git rev-parse --short HEAD)"
GIT_BRANCH="$BRANCH"
BUILD_DATE="$(date '+%d.%m.%Y %H:%M')"
export GIT_COMMIT GIT_BRANCH BUILD_DATE
say "Версия: $GIT_BRANCH@$GIT_COMMIT — $(git log -1 --format='%s')"

# ${1+"$@"} — пустой список аргументов безопасен и в старом bash 3.2 (macOS) при set -u
say "Собираю и запускаю${1+: $*}"
docker compose up -d --build --remove-orphans ${1+"$@"}

say "Состояние сервисов"
docker compose ps

# При полном запуске или явном выборе bot проверяем, что сервис работает.
# Для запуска только db/migrate проверка новой сборки бота не нужна.
check_bot=true
for service in "$@"; do
  case "$service" in
    db|migrate) check_bot=false ;;
    bot) check_bot=true; break ;;
  esac
done
if "$check_bot"; then
  running_services="$(docker compose ps --status running --services)" \
    || die "Не удалось проверить сервисы после обновления."
  printf '%s\n' "$running_services" | grep -qx bot \
    || die "Бот не запустился. Логи: docker compose logs --tail 50 bot"
  running="$(docker compose exec -T bot python -c 'from app.version import version_line; print(version_line())' 2>/dev/null || true)"
  case "$running" in
    *"@$GIT_COMMIT "*) printf '\n\033[32m✅ Запущена актуальная версия: %s\033[0m\n' "$running" ;;
    *) die "Бот запущен, но версия не совпала (в боте: «${running:-нет ответа}», ожидалась $GIT_COMMIT). Логи: docker compose logs --tail 50 bot" ;;
  esac
fi
