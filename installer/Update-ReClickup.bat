@echo off
rem Double-click to install / update reclickup-mcp and the clickup-user-story skill for Claude Desktop.
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist "%~dp0files\install.py" (
  echo.
  echo   [!] Hay GIAI NEN file zip truoc: chuot phai file zip ^> Extract All, roi bam lai file nay
  echo       trong thu muc vua giai nen.
  echo.
  pause
  exit /b 2
)
title Cap nhat reclickup-mcp
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul
if errorlevel 1 (
  echo ==^> Cai uv ^(trinh quan ly Python, can cho reclickup-mcp^)...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)
where uv >nul 2>nul
if errorlevel 1 (
  echo [!!] Khong cai duoc uv. Kiem tra mang roi chay lai, hoac gui file %LOCALAPPDATA%\reclickup\update.log cho nguoi ho tro.
  pause
  exit /b 1
)
set "PYTHONUTF8=1"
uv run --no-project --python 3.12 --with cryptography "%~dp0files\install.py" %*
set "RC=%errorlevel%"
if /i not "%~1"=="--no-pause" (echo   Nhan phim bat ky de dong cua so... & pause >nul)
exit /b %RC%
