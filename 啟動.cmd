@echo off
chcp 65001 >nul
title Horizon Agents
cd /d "%~dp0"
set PYTHONUTF8=1
rem 找 Python：安裝程式建立的虛擬環境 → 安裝程式下載的 Python → launcher\python.txt → py 啟動器 → PATH
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist "runtime\python\python.exe" set "PY=runtime\python\python.exe"
if not defined PY if exist "launcher\python.txt" (
  for /f "usebackq delims=" %%p in ("launcher\python.txt") do set "PY=%%p"
)
if defined PY if /i "%PY:~-11%"=="pythonw.exe" set "PY=%PY:~0,-5%.exe"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY set "PY=python"
%PY% -m harness --start-model
pause
