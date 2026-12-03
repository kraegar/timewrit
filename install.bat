@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "NO_PAUSE=0"
set "AUTO_YES=0"
set "SHOW_HELP=0"

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="--help" set "SHOW_HELP=1"
if /I "%~1"=="-h" set "SHOW_HELP=1"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"
if /I "%~1"=="--yes" set "AUTO_YES=1"
if /I "%~1"=="-y" set "AUTO_YES=1"
shift
goto :parse_args

:args_done
if "!SHOW_HELP!"=="1" goto :show_help

echo.
echo ============================================================
echo   TimeWrit Installer ^(Windows^)
echo ============================================================
echo.

REM 1. Detect and validate Python
set "PY_CMD="
py -3.12 -c "import sys; print(sys.version_info.major)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py -3.12"
    goto :python_found
)

python -c "import sys; print(sys.version_info.major)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
    goto :python_found
)

echo [ERROR] Python 3.12 was not found on PATH.
echo.
echo Please install Python 3.12 from https://www.python.org/downloads/
echo and make sure to check "Add python.exe to PATH" during installation.
goto :fail

:python_found
for /f "delims=" %%V in ('%PY_CMD% -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"') do set "PY_VER=%%V"
for /f "tokens=1,2 delims= " %%A in ('%PY_CMD% -c "import sys; print(sys.version_info.major, sys.version_info.minor)"') do (
    set "PY_MAJOR=%%A"
    set "PY_MINOR=%%B"
)

if not "!PY_MAJOR!"=="3" goto :python_too_old
if !PY_MINOR! LSS 10 goto :python_too_old
if "!PY_MINOR!"=="12" goto :python_ok_312

echo [WARN] Detected Python !PY_VER!. TimeWrit is built and tested on Python 3.12;
echo        other versions may fail installing pinned packages on Windows.
if "!AUTO_YES!"=="1" goto :python_ok_warned
set /p "CONFIRM_PY=Continue anyway? (y/N): "
if /I not "!CONFIRM_PY!"=="y" goto :aborted
goto :python_ok_warned

:python_too_old
echo [ERROR] Detected Python !PY_VER!. Django 5.2 requires Python 3.10+ ^(Python 3.12 recommended^).
echo         Please install Python 3.12 and re-run install.bat.
goto :fail

:python_ok_312
echo [OK] Detected Python !PY_VER! ^(recommended^).

:python_ok_warned
set "VENV_PY=.venv\Scripts\python.exe"
if exist "%VENV_PY%" (
    echo [OK] Existing virtual environment found ^(.venv^).
    goto :venv_ready
)

echo [STEP] Creating virtual environment ^(.venv^)...
%PY_CMD% -m venv .venv
if errorlevel 1 (
    echo [ERROR] Failed to create .venv.
    goto :fail
)
echo [OK] Virtual environment created.

:venv_ready
echo [STEP] Upgrading pip...
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 (
    echo [WARN] Could not upgrade pip; continuing with current pip.
)

echo [STEP] Installing dependencies from requirements.txt...
"%VENV_PY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install Python dependencies.
    goto :fail
)
"%VENV_PY%" -c "import hashlib, pathlib; pathlib.Path('.venv/.requirements.sha256').write_text(hashlib.sha256(pathlib.Path('requirements.txt').read_bytes()).hexdigest(), encoding='utf-8')"
echo [OK] Dependencies installed.

if exist ".env" (
    echo [OK] Existing .env found ^(kept unchanged^).
    goto :env_ready
)

if not exist ".env.example" (
    echo [ERROR] .env.example was not found in the repository root.
    goto :fail
)

echo [STEP] Creating .env from .env.example with a fresh SECRET_KEY...
copy /Y .env.example .env >nul
if errorlevel 1 (
    echo [ERROR] Failed to copy .env.example to .env.
    goto :fail
)
"%VENV_PY%" -c "import pathlib, secrets; p = pathlib.Path('.env'); txt = p.read_text(encoding='utf-8'); p.write_text(txt.replace('django-insecure-your-secret-key-here', secrets.token_urlsafe(50), 1), encoding='utf-8')"
if errorlevel 1 (
    echo [WARN] Could not generate SECRET_KEY automatically; please review .env.
) else (
    echo [OK] .env created.
)

:env_ready
echo [STEP] Applying database migrations...
"%VENV_PY%" manage.py migrate
if errorlevel 1 (
    echo [ERROR] Database migration failed.
    goto :fail
)
echo [OK] Database ready.

"%VENV_PY%" manage.py shell -c "import sys; from django.contrib.auth import get_user_model; sys.exit(0 if get_user_model().objects.filter(is_superuser=True).exists() else 1)" >nul 2>&1
if not errorlevel 1 (
    echo [OK] Admin account already exists.
    goto :install_done
)

if "!AUTO_YES!"=="1" (
    echo [INFO] No admin account found yet. Run "%VENV_PY% manage.py createsuperuser" later to create one.
    goto :install_done
)

echo.
set /p "CREATE_SU=No admin account found. Create one now? (Y/n): "
if /I "!CREATE_SU!"=="n" goto :install_done
"%VENV_PY%" manage.py createsuperuser
if errorlevel 1 (
    echo [WARN] Superuser creation was skipped or cancelled. You can run it later with:
    echo        .venv\Scripts\python.exe manage.py createsuperuser
)

:install_done
echo.
echo ============================================================
echo   TimeWrit installation complete!
echo   Run or double-click launch.bat anytime to update and start.
echo ============================================================
echo.
if "!NO_PAUSE!"=="0" pause
exit /b 0

:show_help
echo Usage: install.bat [options]
echo.
echo Options:
echo   -h, --help      Show this help message and exit
echo   -y, --yes       Accept non-3.12 Python warnings without prompting
echo       --no-pause  Do not pause before exiting
exit /b 0

:aborted
echo.
echo Installation cancelled.
if "!NO_PAUSE!"=="0" pause
exit /b 1

:fail
echo.
echo Installation failed. Review the error above and try again.
if "!NO_PAUSE!"=="0" pause
exit /b 1
