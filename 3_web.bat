@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONUNBUFFERED=1
set "PY="
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" "%LOCALAPPDATA%\Programs\Python\Python310\python.exe" "C:\Program Files\Python313\python.exe" "C:\Program Files\Python312\python.exe") do (
    if not defined PY if exist %%P set PY="%%~P"
)
if not defined PY (
    py -3 --version >nul 2>nul && set "PY=py -3"
)
if not defined PY (
    echo Python tapilmadi. Evvelce 1_check.bat faylini acin.
    pause
    exit /b 1
)
if not exist logs mkdir logs
echo Multi-Agent AI OSINT interfeysi acilir: http://127.0.0.1:8765
echo Brauzer ozu acilacaq. Bu pencereni BAGLAMAYIN - baglasaniz interfeys dayanir.
echo.
%PY% -m osint web
echo.
echo Server dayandi. Yuxaridaki mesajlara baxin.
pause
