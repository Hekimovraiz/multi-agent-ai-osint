@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "REPO=https://github.com/Hekimovraiz/multi-agent-ai-osint.git"
echo ============================================================
echo  Multi-Agent AI OSINT  -^>  GitHub
echo  %REPO%
echo ============================================================
echo.

rem ---- 1. Git ----
set "GIT=git"
where git >nul 2>nul
if errorlevel 1 (
    if exist "C:\Program Files\Git\cmd\git.exe" (
        set "GIT=C:\Program Files\Git\cmd\git.exe"
    ) else (
        echo Git tapilmadi. Git qurasdirilir - winget, 1-2 deqiqe...
        winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements
        if exist "C:\Program Files\Git\cmd\git.exe" (
            set "GIT=C:\Program Files\Git\cmd\git.exe"
        ) else (
            echo [XETA] Git qurasdirilmadi. https://git-scm.com/download/win saytindan yukleyin.
            pause
            exit /b 1
        )
    )
)
echo [1/6] Git hazirdir.

rem ---- 2. Repo ----
if not exist ".git" (
    "%GIT%" init -q
    echo [2/6] Yeni git repo yaradildi.
) else (
    echo [2/6] Git repo artiq var.
)

rem ---- 3. Identity (only for this repo, only if not set) ----
"%GIT%" config user.name >nul 2>nul || "%GIT%" config user.name "Hekimovraiz"
"%GIT%" config user.email >nul 2>nul || "%GIT%" config user.email "Hekimovraiz@users.noreply.github.com"
echo [3/6] Mueliflik: 
"%GIT%" config user.name

rem ---- 4. Stage + SAFETY CHECK ----
"%GIT%" add -A
"%GIT%" ls-files --cached > "%TEMP%\osint_files.txt"
findstr /R /I /C:"^\.env$" /C:"^logs/" /C:"\.db$" /C:"\.db-" /C:"^reports/run" /C:"models_discovered" "%TEMP%\osint_files.txt" >nul
if not errorlevel 1 (
    echo.
    echo [TEHLUKE] Gizli ve ya sexsi fayl repoya dusmek uzredir. Gonderme DAYANDIRILDI:
    findstr /R /I /C:"^\.env$" /C:"^logs/" /C:"\.db$" /C:"\.db-" /C:"^reports/run" /C:"models_discovered" "%TEMP%\osint_files.txt"
    "%GIT%" reset -q
    pause
    exit /b 1
)
for /f %%N in ('type "%TEMP%\osint_files.txt" ^| find /c /v ""') do set COUNT=%%N
echo [4/6] Tehlukesizlik yoxlamasi kecdi: !COUNT! fayl, .env / data / logs / reports daxil deyil.

rem ---- 5. Commit ----
"%GIT%" diff --cached --quiet
if errorlevel 1 (
    > "%TEMP%\osint_msg.txt" echo Initial commit: Multi-Agent AI OSINT
    >> "%TEMP%\osint_msg.txt" echo.
    >> "%TEMP%\osint_msg.txt" echo Multi-agent OSINT research system: 19 AI providers behind one adapter layer,
    >> "%TEMP%\osint_msg.txt" echo router with automatic fallback, shared knowledge base, source verification
    >> "%TEMP%\osint_msg.txt" echo with Admiralty ratings, local web interface and offline test suite.
    "%GIT%" commit -q -F "%TEMP%\osint_msg.txt"
    echo [5/6] Commit yaradildi.
) else (
    echo [5/6] Yeni deyisiklik yoxdur, commit atlanildi.
)

rem ---- 6. Push ----
"%GIT%" branch -M main
"%GIT%" remote get-url origin >nul 2>nul && "%GIT%" remote set-url origin "%REPO%" || "%GIT%" remote add origin "%REPO%"
echo [6/6] GitHub-a gonderilir. Brauzerde GitHub girisi acilsa, daxil olub icaze verin...
"%GIT%" push -u origin main
if errorlevel 1 (
    echo.
    echo [XETA] Gonderilmedi. En cox rast gelinen sebebler:
    echo   - GitHub-a giris edilmedi ve ya icaze verilmedi: fayli yeniden acin.
    echo   - GitHub-da repo yaradilarken README / license elave olunub: bunu mene yazin.
    pause
    exit /b 1
)
echo.
echo ============================================================
echo  HAZIRDIR:  https://github.com/Hekimovraiz/multi-agent-ai-osint
echo ============================================================
start "" "https://github.com/Hekimovraiz/multi-agent-ai-osint"
pause
