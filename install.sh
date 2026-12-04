#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

AUTO_YES=0

show_help() {
    cat <<'EOF'
Usage: ./install.sh [options]

Options:
  -h, --help  Show this help message and exit
  -y, --yes   Accept non-3.12 Python warnings without prompting
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help)
            show_help
            exit 0
            ;;
        -y|--yes)
            AUTO_YES=1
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
echo "  TimeWrit Installer (macOS / Linux)"
echo "============================================================"
echo ""

PY_CMD=""
for candidate in python3.12 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c "import sys; print(sys.version_info.major)" >/dev/null 2>&1; then
        PY_CMD="$candidate"
        break
    fi
done

if [[ -z "$PY_CMD" ]]; then
    echo "[ERROR] Python 3.12 was not found on PATH."
    echo "Please install Python 3.12 and re-run ./install.sh."
    exit 1
fi

PY_VER="$("$PY_CMD" -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')")"
read -r PY_MAJOR PY_MINOR < <("$PY_CMD" -c "import sys; print(sys.version_info.major, sys.version_info.minor)")

if [[ "$PY_MAJOR" -ne 3 || "$PY_MINOR" -lt 10 ]]; then
    echo "[ERROR] Detected Python ${PY_VER}. Django 5.2 requires Python 3.10+ (Python 3.12 recommended)."
    exit 1
elif [[ "$PY_MINOR" -eq 12 ]]; then
    echo "[OK] Detected Python ${PY_VER} (recommended)."
else
    echo "[WARN] Detected Python ${PY_VER}. TimeWrit is built and tested on Python 3.12;"
    echo "       other versions may fail installing pinned packages."
    if [[ "$AUTO_YES" -eq 0 ]]; then
        read -r -p "Continue anyway? (y/N): " CONFIRM_PY
        if [[ ! "$CONFIRM_PY" =~ ^[Yy]$ ]]; then
            echo "Installation cancelled."
            exit 1
        fi
    fi
fi

VENV_PY=".venv/bin/python"
if [[ -x "$VENV_PY" ]]; then
    echo "[OK] Existing virtual environment found (.venv)."
else
    echo "[STEP] Creating virtual environment (.venv)..."
    "$PY_CMD" -m venv .venv
    echo "[OK] Virtual environment created."
fi

echo "[STEP] Upgrading pip..."
if ! "$VENV_PY" -m pip install --upgrade pip; then
    echo "[WARN] Could not upgrade pip; continuing with current pip."
fi

echo "[STEP] Installing dependencies from requirements.txt..."
"$VENV_PY" -m pip install -r requirements.txt
"$VENV_PY" -c "import hashlib, pathlib; pathlib.Path('.venv/.requirements.sha256').write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(), encoding='utf-8')"
echo "[OK] Dependencies installed."

if [[ -f ".env" ]]; then
    echo "[OK] Existing .env found (kept unchanged)."
else
    if [[ ! -f ".env.example" ]]; then
        echo "[ERROR] .env.example was not found in the repository root."
        exit 1
    fi
    echo "[STEP] Creating .env from .env.example with a fresh SECRET_KEY..."
    cp .env.example .env
    "$VENV_PY" -c "import pathlib, secrets; p = pathlib.Path('.env'); txt = p.read_text(encoding='utf-8'); p.write_text(txt.replace('django-insecure-your-secret-key-here', secrets.token_urlsafe(50), 1), encoding='utf-8')"
    echo "[OK] .env created."
fi

echo "[STEP] Applying database migrations..."
"$VENV_PY" manage.py migrate
echo "[OK] Database ready."

if "$VENV_PY" manage.py shell -c "import sys; from django.contrib.auth import get_user_model; sys.exit(0 if get_user_model().objects.filter(is_superuser=True).exists() else 1)" >/dev/null 2>&1; then
    echo "[OK] Admin account already exists."
elif [[ "$AUTO_YES" -eq 1 ]]; then
    echo "[INFO] No admin account found yet. Run '$VENV_PY manage.py createsuperuser' later to create one."
else
    echo ""
    read -r -p "No admin account found. Create one now? (Y/n): " CREATE_SU
    if [[ ! "$CREATE_SU" =~ ^[Nn]$ ]]; then
        "$VENV_PY" manage.py createsuperuser || {
            echo "[WARN] Superuser creation was skipped or cancelled. You can run it later with:"
            echo "       $VENV_PY manage.py createsuperuser"
        }
    fi
fi

echo ""
echo "============================================================"
echo "  TimeWrit installation complete!"
echo "  Run ./launch.sh anytime to update and start TimeWrit."
echo "============================================================"
echo ""
