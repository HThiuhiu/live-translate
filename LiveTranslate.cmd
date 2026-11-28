@echo off
rem Bam dup de chay. Them tham so de dung lenh phu, vd:  LiveTranslate.cmd doctor   /   LiveTranslate.cmd route --restore
chcp 65001 > nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" -m live_translate %*
if errorlevel 1 pause
