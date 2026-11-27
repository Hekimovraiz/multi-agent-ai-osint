@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "GIT=git"
where git >nul 2>nul || set "GIT=C:\Program Files\Git\cmd\git.exe"
echo Son commit-den "Co-Authored-By: Claude" setri silinir...
> "%TEMP%\osint_msg.txt" echo Initial commit: Multi-Agent AI OSINT
>> "%TEMP%\osint_msg.txt" echo.
>> "%TEMP%\osint_msg.txt" echo Multi-agent OSINT research system: 19 AI providers behind one adapter layer,
>> "%TEMP%\osint_msg.txt" echo router with automatic fallback, shared knowledge base, source verification
>> "%TEMP%\osint_msg.txt" echo with Admiralty ratings, local web interface and offline test suite.
"%GIT%" add 4_github_push.bat 5_remove_coauthor.bat
"%GIT%" commit -q --amend -F "%TEMP%\osint_msg.txt"
if errorlevel 1 (
    echo [XETA] Commit deyisdirilmedi.
    pause
    exit /b 1
)
echo Yeni commit mesaji:
"%GIT%" log -1 --format=%%B
echo GitHub-a gonderilir...
"%GIT%" push --force-with-lease origin main
if errorlevel 1 (
    echo [XETA] Gonderilmedi. Pencerdeki mesaji mene gonderin.
    pause
    exit /b 1
)
echo.
echo HAZIRDIR. GitHub sehifesini yenileyin: yalniz Hekimovraiz gorunecek.
start "" "https://github.com/Hekimovraiz/multi-agent-ai-osint"
pause
