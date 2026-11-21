@echo off
rem Windows entry point for bin\setu-demo.ps1. Runs it without changing the machine's
rem PowerShell execution policy (the policy applies to this one process only).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setu-demo.ps1" %*
exit /b %ERRORLEVEL%
