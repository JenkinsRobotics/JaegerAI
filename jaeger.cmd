@echo off
REM jaeger.cmd — clean Windows operator launcher for JaegerAI (CLI / TUI / Gateway / Doctor / Setup).
setlocal enabledelayedexpansion

set "REPO_ROOT=%~dp0"
if "%REPO_ROOT:~-1%"=="\" set "REPO_ROOT=%REPO_ROOT:~0,-1%"

if /I "%~1"=="setup" (
    shift
    powershell -NoProfile -ExecutionPolicy Bypass -File "%REPO_ROOT%\install.ps1" %*
    exit /b %ERRORLEVEL%
)

set "DEFAULT_VENV=%USERPROFILE%\.jaeger\venv"
if /I "%~1"=="core" (
    set "DEFAULT_VENV=%USERPROFILE%\.jaeger\core-venv"
)

if defined JAEGER_VENV (
    set "VENV_DIR=%JAEGER_VENV%"
) else (
    set "VENV_DIR=%DEFAULT_VENV%"
)

set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [jaeger] Environment not installed yet at %VENV_DIR%. 1>&2
    if /I "%~1"=="core" (
        echo Run: .\install.ps1 -Profile core 1>&2
    ) else (
        echo Run: .\install.ps1 -Profile full 1>&2
    )
    exit /b 1
)

set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPYCACHEPREFIX=%USERPROFILE%\.cache\jaeger\pycache"
if defined PYTHONPATH (
    set "PYTHONPATH=%REPO_ROOT%;%PYTHONPATH%"
) else (
    set "PYTHONPATH=%REPO_ROOT%"
)

"%VENV_PY%" -B -m jaeger_ai %*
exit /b %ERRORLEVEL%
