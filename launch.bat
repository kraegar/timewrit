@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "NO_UPDATE=0"
set "NO_BROWSER=0"
set "NO_PAUSE=0"
set "SHOW_HELP=0"

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="--help" set "SHOW_HELP=1"
if /I "%~1"=="-h" set "SHOW_HELP=1"
if /I "%~1"=="--no-update" set "NO_UPDATE=1"
if /I "%~1"=="--no-browser" set "NO_BROWSER=1"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"
shift
goto :parse_args

:args_done
if "!SHOW_HELP!"=="1" goto :show_help

echo.
echo ============================================================
echo   TimeWrit Launcher ^(Windows^)
echo ============================================================
echo.

set "VENV_PY=.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [ERROR] Virtual environment not found at .venv\Scripts\python.exe.
    echo         Please run install.bat first.
    goto :fail
)

if exist ".env" goto :env_checked
if not exist ".env.example" (
    echo [ERROR] Missing .env and .env.example.
    goto :fail
)
echo [INFO] .env was missing; creating from .env.example...
copy /Y .env.example .env >nul
"%VENV_PY%" -c "import pathlib, secrets; p = pathlib.Path('.env'); txt = p.read_text(encoding='utf-8'); p.write_text(txt.replace('django-insecure-your-secret-key-here', secrets.token_urlsafe(50), 1), encoding='utf-8')"

:env_checked
if "!NO_UPDATE!"=="1" (
    echo [INFO] Skipping update checks ^(--no-update^).
    goto :check_migrations
)

if not exist ".git" (
    echo [INFO] Not a git repository; skipping automatic code update.
    goto :check_deps
)

where git >nul 2>&1
if errorlevel 1 (
    echo [INFO] Git not detected on PATH; skipping automatic code update.
    goto :check_deps
)

echo [STEP] Checking for updates ^(git pull --ff-only^)...
git pull --ff-only
if errorlevel 1 (
    echo [WARN] Could not pull updates ^(offline, detached/untracked branch, or local edits^).
    echo        Continuing with the current local version...
)

:check_deps
"%VENV_PY%" -c "import hashlib, pathlib, sys; cur = hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(); stamp = pathlib.Path('.venv/.requirements.sha256'); sys.exit(0 if stamp.exists() and stamp.read_text(encoding='utf-8').strip() == cur else 1)" >nul 2>&1
if not errorlevel 1 (
    echo [OK] Dependencies are up to date.
    goto :check_migrations
)

echo [STEP] Dependencies changed; running pip install -r requirements.txt...
"%VENV_PY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to update dependencies.
    goto :fail
)
"%VENV_PY%" -c "import hashlib, pathlib; pathlib.Path('.venv/.requirements.sha256').write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(), encoding='utf-8')"
echo [OK] Dependencies updated.

:check_migrations
"%VENV_PY%" manage.py migrate --check >nul 2>&1
if not errorlevel 1 (
    echo [OK] Database migrations are up to date.
    goto :start_server
)

set "BACKUP_FILE="
if exist "db.sqlite3" (
    for /f "delims=" %%B in ('%VENV_PY% -c "import datetime, pathlib, shutil; src = pathlib.Path('db.sqlite3'); d = pathlib.Path('data/backups'); d.mkdir(parents=True, exist_ok=True); dst = d / ('db.sqlite3.' + datetime.datetime.now().strftime('%%Y%%m%%d-%%H%%M%%S') + '.bak'); shutil.copy2(src, dst); print(dst)"') do set "BACKUP_FILE=%%B"
)
if defined BACKUP_FILE echo [INFO] Backed up db.sqlite3 to !BACKUP_FILE!

echo [STEP] Applying pending database migrations...
"%VENV_PY%" manage.py migrate
if errorlevel 1 (
    echo [ERROR] Database migration failed.
    if defined BACKUP_FILE echo         Your pre-migration database backup is saved at: !BACKUP_FILE!
    goto :fail
)
echo [OK] Database migrations applied.

:start_server
set "RUNSERVER_ADDR=127.0.0.1:8000"
for /f "delims=" %%A in ('%VENV_PY% -c "import pathlib; lines = pathlib.Path('.env').read_text(encoding='utf-8', errors='ignore').splitlines() if pathlib.Path('.env').exists() else []; vals = [l.split('=', 1)[1].strip() for l in lines if l.strip().startswith('RUNSERVER_ADDR=')]; print(vals[-1] if vals and vals[-1] else '127.0.0.1:8000')"') do set "RUNSERVER_ADDR=%%A"

for /f "tokens=1,2,3 delims= " %%H in ('%VENV_PY% -c "addr = '%RUNSERVER_ADDR%'; host, _, port = addr.rpartition(':'); host = host.strip('[]') if host else '127.0.0.1'; host = '127.0.0.1' if host in ('', '0.0.0.0', '::') else host; port = port if port else '8000'; print(host, port, f'http://{host}:{port}/')"') do (
    set "BROWSER_HOST=%%H"
    set "BROWSER_PORT=%%I"
    set "BROWSER_URL=%%J"
)

echo.
echo   Starting development server at !BROWSER_URL!
echo   Press Ctrl+C to stop TimeWrit.
echo.

if "!NO_BROWSER!"=="0" (
    start /b "" "%VENV_PY%" -c "import socket, time, webbrowser; h='%BROWSER_HOST%'; p=%BROWSER_PORT%; u='%BROWSER_URL%'; exec('for _ in range(30):\n try:\n  with socket.create_connection((h, p), 0.5): webbrowser.open(u); break\n except OSError: time.sleep(0.5)')"
)

"%VENV_PY%" manage.py runserver !RUNSERVER_ADDR!
if errorlevel 1 goto :fail
exit /b 0

:show_help
echo Usage: launch.bat [options]
echo.
echo Options:
echo   -h, --help        Show this help message and exit
echo       --no-update   Skip git pull and dependency checks
echo       --no-browser  Do not open TimeWrit in the web browser automatically
echo       --no-pause    Do not pause on error exit
exit /b 0

:fail
echo.
echo Launch failed. Review the error above and try again.
if "!NO_PAUSE!"=="0" pause
exit /b 1
