@echo off
setlocal
cd /d "%~dp0"
if defined SLAI_PYTHON goto configured
if exist "D:\conda_envs\slai\python.exe" (
    set "SLAI_PYTHON=D:\conda_envs\slai\python.exe"
) else (
    set "SLAI_PYTHON=python"
)
:configured
"%SLAI_PYTHON%" run.py %*
if errorlevel 1 pause
endlocal
