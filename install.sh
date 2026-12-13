#!/usr/bin/env bash
# Установка Тихона на сервер через Docker.
#
#   git clone https://github.com/Aionics/tikhon_interlocutor.git
#   cd tikhon_interlocutor && ./install.sh
#
# Повторный запуск пересобирает и перезапускает контейнер, .env и база не трогаются.
#   ./install.sh --update   сначала подтянуть свежий код из git
set -euo pipefail
cd "$(dirname "$0")"

say()  { printf '\033[1m%s\033[0m\n' "$*"; }
fail() { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# Записать KEY=value в .env: старая строка KEY= заменяется, комментарии не трогаются.
set_env() {
  local key="$1" value="$2" tmp
  tmp="$(mktemp)"
  grep -v "^${key}=" .env > "$tmp" || true
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  cat "$tmp" > .env
  rm -f "$tmp"
}

# --- 1. Docker ----------------------------------------------------------
command -v docker >/dev/null 2>&1 || fail "Нет Docker. Установите: https://docs.docker.com/engine/install/"
docker compose version >/dev/null 2>&1 || fail "Нет docker compose (плагин v2). Установите: https://docs.docker.com/compose/install/linux/"
docker info >/dev/null 2>&1 || fail "Docker не отвечает. Запущен ли он и есть ли у пользователя права (группа docker или sudo)?"

# --- 2. Свежий код ------------------------------------------------------
if [ "${1:-}" = "--update" ]; then
  say "Обновляю код"
  git pull --ff-only
fi

# --- 3. Настройки модели ------------------------------------------------
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  if [ -t 0 ]; then
    say "Какую модель использовать?"
    echo "  1) Groq (бесплатный ключ: https://console.groq.com/keys)"
    echo "  2) Ollama на этом же сервере"
    echo "  3) Другую, впишу в .env сам"
    read -rp "Номер [1]: " choice
    case "${choice:-1}" in
      1)
        read -rsp "Ключ Groq (ввод не виден): " key; echo
        [ -n "$key" ] || fail "Ключ пустой. Впишите его в .env (LLM_API_KEY) и запустите ./install.sh ещё раз."
        read -rp "Модель [openai/gpt-oss-120b]: " model
        set_env LLM_BASE_URL "https://api.groq.com/openai/v1"
        set_env LLM_API_KEY "$key"
        set_env LLM_MODEL "${model:-openai/gpt-oss-120b}"
        set_env LLM_REASONING_EFFORT ""
        ;;
      2)
        read -rp "Модель [gemma4:e4b]: " model
        set_env LLM_BASE_URL "http://host.docker.internal:11434/v1"
        set_env LLM_MODEL "${model:-gemma4:e4b}"
        echo "Ollama должна слушать не только 127.0.0.1, иначе контейнер её не увидит (OLLAMA_HOST=0.0.0.0 или адрес моста docker)."
        ;;
      *)
        say "Впишите модель в .env и запустите ./install.sh ещё раз."
        exit 0
        ;;
    esac
  else
    say "Создан .env из примера. Впишите в него модель и запустите ./install.sh ещё раз."
    exit 0
  fi
else
  say "Настройки уже есть в .env, оставляю как есть"
fi

# --- 4. Сборка и запуск -------------------------------------------------
say "Собираю и запускаю контейнер (первый раз несколько минут)"
docker compose up -d --build

# --- 5. Ждём, пока поднимется -------------------------------------------
say "Жду ответа сервера"
for _ in $(seq 1 30); do
  if docker compose exec -T tikhon python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" >/dev/null 2>&1; then
    say "Готово: http://127.0.0.1:8818 (на сервере)."
    echo "Порт открыт только на localhost: снаружи заходите через nginx с паролем или SSH-туннель:"
    echo "  ssh -L 8818:127.0.0.1:8818 <сервер>"
    echo "Логи: docker compose logs -f   Остановить: docker compose down   База: том tikhon-data"
    exit 0
  fi
  sleep 2
done
docker compose logs --tail 40
fail "Сервер не ответил за минуту, логи выше."
