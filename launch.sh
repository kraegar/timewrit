#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

NO_UPDATE=0
NO_BROWSER=0

show_help() {
    cat <<'EOF'
Usage: ./launch.sh [options]

Options:
  -h, --help        Show this help message and exit
      --no-update   Skip git pull and dependency checks
      --no-browser  Do not open TimeWrit in the web browser automatically
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            show_help
            exit 0
            ;;
        --no-update)
            NO_UPDATE=1
            shift
            ;;
        --no-browser)
            NO_BROWSER=1
            shift
            ;;
        *)
            echo "[ERROR] Unknown option: $1"
            show_help
            exit 1
            ;;
    esac
done

echo ""
echo "============================================================"
echo "  TimeWrit Launcher (macOS / Linux)"
echo "============================================================"
echo ""

VENV_PY=".venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
    echo "[ERROR] Virtual environment not found at .venv/bin/python."
    echo "        Please run ./install.sh first."
    exit 1
fi

if [[ ! -f ".env" ]]; then
    if [[ ! -f ".env.example" ]]; then
        echo "[ERROR] Missing .env and .env.example."
        exit 1
    fi
    echo "[INFO] .env was missing; creating from .env.example..."
    cp .env.example .env
    "$VENV_PY" -c "import pathlib, secrets; p = pathlib.Path('.env'); txt = p.read_text(encoding='utf-8'); p.write_text(txt.replace('django-insecure-your-secret-key-here', secrets.token_urlsafe(50), 1), encoding='utf-8')"
fi

if [[ "$NO_UPDATE" -eq 0 ]]; then
    if [[ -d ".git" ]] && command -v git >/dev/null 2>&1; then
        echo "[STEP] Checking for updates (git pull --ff-only)..."
        if ! git pull --ff-only; then
            echo "[WARN] Could not pull updates (offline, detached/untracked branch, or local edits)."
            echo "       Continuing with the current local version..."
        fi
    else
        echo "[INFO] Git not detected or not a git repository; skipping automatic code update."
    fi

    if "$VENV_PY" -c "import hashlib, pathlib, sys; cur = hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(); stamp = pathlib.Path('.venv/.requirements.sha256'); sys.exit(0 if stamp.exists() and stamp.read_text(encoding='utf-8').strip() == cur else 1)" >/dev/null 2>&1; then
        echo "[OK] Dependencies are up to date."
    else
        echo "[STEP] Dependencies changed; running pip install -r requirements.txt..."
        "$VENV_PY" -m pip install -r requirements.txt
        "$VENV_PY" -c "import hashlib, pathlib; pathlib.Path('.venv/.requirements.sha256').write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(), encoding='utf-8')"
        echo "[OK] Dependencies updated."
    fi
else
    echo "[INFO] Skipping update checks (--no-update)."
fi

if "$VENV_PY" manage.py migrate --check >/dev/null 2>&1; then
    echo "[OK] Database migrations are up to date."
else
    BACKUP_FILE=""
    if [[ -f "db.sqlite3" ]]; then
        BACKUP_FILE="$("$VENV_PY" -c "import datetime, pathlib, shutil; src = pathlib.Path('db.sqlite3'); d = pathlib.Path('data/backups'); d.mkdir(parents=True, exist_ok=True); dst = d / ('db.sqlite3.' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '.bak'); shutil.copy2(src, dst); print(dst)")"
        echo "[INFO] Backed up db.sqlite3 to ${BACKUP_FILE}"
    fi

    echo "[STEP] Applying pending database migrations..."
    if ! "$VENV_PY" manage.py migrate; then
        echo "[ERROR] Database migration failed."
        if [[ -n "$BACKUP_FILE" ]]; then
            echo "        Your pre-migration database backup is saved at: ${BACKUP_FILE}"
        fi
        exit 1
    fi
    echo "[OK] Database migrations applied."
fi

RUNSERVER_ADDR="$("$VENV_PY" -c "import pathlib; lines = pathlib.Path('.env').read_text(encoding='utf-8', errors='ignore').splitlines() if pathlib.Path('.env').exists() else []; vals = [l.split('=', 1)[1].strip() for l in lines if l.strip().startswith('RUNSERVER_ADDR=')]; print(vals[-1] if vals and vals[-1] else '127.0.0.1:8000')")"
read -r BROWSER_HOST BROWSER_PORT BROWSER_URL < <("$VENV_PY" -c "addr = '${RUNSERVER_ADDR}'; host, _, port = addr.rpartition(':'); host = host.strip('[]') if host else '127.0.0.1'; host = '127.0.0.1' if host in ('', '0.0.0.0', '::') else host; port = port if port else '8000'; print(host, port, f'http://{host}:{port}/')")

echo ""
echo "  Starting development server at ${BROWSER_URL}"
echo "  Press Ctrl+C to stop TimeWrit."
echo ""

if [[ "$NO_BROWSER" -eq 0 ]]; then
    "$VENV_PY" -c "
import socket, time, webbrowser
host, port, url = '${BROWSER_HOST}', int('${BROWSER_PORT}'), '${BROWSER_URL}'
for _ in range(30):
    try:
        with socket.create_connection((host, port), 0.5):
            try:
                webbrowser.open(url)
            except Exception:
                pass
            break
    except OSError:
        time.sleep(0.5)
" >/dev/null 2>&1 &
fi

exec "$VENV_PY" manage.py runserver "$RUNSERVER_ADDR"
