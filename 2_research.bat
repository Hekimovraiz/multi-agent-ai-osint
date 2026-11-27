@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist logs mkdir logs

set "PY="
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" "%LOCALAPPDATA%\Programs\Python\Python310\python.exe" "C:\Program Files\Python313\python.exe" "C:\Program Files\Python312\python.exe" "C:\Program Files\Python311\python.exe") do (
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
set "TOPIC=%~1"
if "%TOPIC%"=="" set /p "TOPIC=Arasdirma movzusu: "
set "MODE=%~2"
if "%MODE%"=="" set "MODE=quick"
echo Arasdirma basladi (rejim: %MODE%). Bu pencere aciq qalsin...
%PY% -m osint research "%TOPIC%" --mode %MODE% > logs\research.log 2>&1
echo BITDI >> logs\research.log
type logs\research.log
echo.
echo Hesabat reports qovlugundadir.
pause
