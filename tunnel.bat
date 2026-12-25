@echo off
"%USERPROFILE%\cloudflared.exe" tunnel --url http://localhost:8000
pause
