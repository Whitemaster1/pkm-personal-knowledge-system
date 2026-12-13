#!/usr/bin/env sh
set -eu

# 若 DATABASE_URL 指向 MySQL，则循环等待数据库端口连通（最多 60 秒）
if [ -n "${DATABASE_URL:-}" ]; then
  case "$DATABASE_URL" in
    mysql://*|mysql2://*|MYSQL://*|MYSQL2://*)
      python - <<'PY'
import os
import socket
import sys
import time
from urllib.parse import urlparse

url = os.environ.get("DATABASE_URL", "")
parsed = urlparse(url)
host = parsed.hostname or "mysql"
port = parsed.port or 3306
deadline = time.monotonic() + 60.0

print(f"[entrypoint] Waiting for MySQL at {host}:{port} (timeout 60s)...", flush=True)
while True:
    try:
        with socket.create_connection((host, port), timeout=2.0):
            print(f"[entrypoint] MySQL is reachable at {host}:{port}.", flush=True)
            break
    except OSError as exc:
        if time.monotonic() >= deadline:
            print(
                f"[entrypoint] ERROR: Timed out waiting for MySQL at {host}:{port}: {exc}",
                file=sys.stderr,
                flush=True,
            )
            sys.exit(1)
        time.sleep(1.5)
PY
      ;;
  esac
fi

# 识别是否为测试/检查类命令，非测试命令启动前自动迁移并收集静态资源
is_test_cmd=0
case "${1:-}" in
  pytest|*/pytest|ruff|*/ruff)
    is_test_cmd=1
    ;;
  python|python3|*/python|*/python3)
    case "${2:-}" in
      manage.py)
        case "${3:-}" in
          check|makemigrations|test)
            is_test_cmd=1
            ;;
        esac
        ;;
      -m)
        case "${3:-}" in
          pytest|ruff)
            is_test_cmd=1
            ;;
        esac
        ;;
    esac
    ;;
  sh|bash|/bin/sh|/bin/bash)
    is_test_cmd=1
    ;;
esac

if [ "$is_test_cmd" -eq 0 ]; then
  echo "[entrypoint] Running database migrations..."
  python manage.py migrate --noinput
  echo "[entrypoint] Collecting static files..."
  python manage.py collectstatic --noinput
fi

# 无参数或默认 gunicorn 占位参数时，按环境变量启动 Gunicorn；否则透传自定义命令
if [ "$#" -eq 0 ] || { [ "$#" -eq 1 ] && [ "$1" = "gunicorn" ]; }; then
  exec gunicorn config.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-2}" \
    --threads "${GUNICORN_THREADS:-4}" \
    --timeout "${GUNICORN_TIMEOUT:-120}"
fi

exec "$@"
