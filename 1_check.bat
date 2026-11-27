@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
if not exist logs mkdir logs
echo ============================================
echo  OSINT - qurasdirma ve yoxlama
echo ============================================

set "PY="
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" "%LOCALAPPDATA%\Programs\Python\Python310\python.exe" "C:\Program Files\Python313\python.exe" "C:\Program Files\Python312\python.exe" "C:\Program Files\Python311\python.exe") do (
    if not defined PY if exist %%P set PY="%%~P"
)
if not defined PY (
    py -3 --version >nul 2>nul && set "PY=py -3"
)

if not defined PY (
    echo Python tapilmadi. Python 3.12 qurasdirilir - winget, 1-3 deqiqe...
    winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements

    set "PY="
    for %%P in ("%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" "%LOCALAPPDATA%\Programs\Python\Python310\python.exe" "C:\Program Files\Python313\python.exe" "C:\Program Files\Python312\python.exe" "C:\Program Files\Python311\python.exe") do (
        if not defined PY if exist %%P set PY="%%~P"
    )
    if not defined PY (
        py -3 --version >nul 2>nul && set "PY=py -3"
    )
    
)
if not defined PY (
    echo.
    echo [XETA] Python avtomatik qurasdirilmadi.
    echo https://www.python.org/downloads/ saytindan yukleyin,
    echo qurasdirarken "Add python.exe to PATH" isaretleyin, sonra bu fayli yeniden acin.
    echo Python tapilmadi > logs\check.log
    pause
    exit /b 1
)
echo Python: %PY%
echo [1/2] Paketler qurasdirilir...
(echo PY=%PY% & %PY% --version) > logs\check.log 2>&1
%PY% -m pip install -q --disable-pip-version-check --no-warn-script-location -r requirements.txt >> logs\check.log 2>&1
echo [2/2] Modeller yoxlanilir...
%PY% -m osint providers >> logs\check.log 2>&1
echo [3/3] Islek modeller axtarilir...
%PY% -m osint sync >> logs\check.log 2>&1
%PY% -m osint check >> logs\check.log 2>&1
echo BITDI >> logs\check.log
echo.
type logs\check.log
echo.
echo Bu pencereni baglaya bilersiniz.
pause
