@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Desinstallation de Shared-Engine pour Dofus 3

echo ========================================================
echo   Shared-Engine - Desinstallation (Dofus 3)
echo ========================================================
echo.

tasklist /FI "IMAGENAME eq Dofus.exe" 2>nul | find /I "Dofus.exe" >nul
if not errorlevel 1 (
    echo [ATTENTION] Dofus.exe est actuellement ouvert.
    echo Ferme toutes tes fenetres Dofus puis relance ce script.
    echo.
    pause
    exit /b 1
)

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "$p = Join-Path $env:APPDATA 'zaap\repositories\production\dofus\dofus3\release.json'; if (Test-Path $p) { try { $j = Get-Content $p -Raw | ConvertFrom-Json; if ($j.location -and (Test-Path (Join-Path $j.location 'Dofus.exe'))) { Write-Output $j.location; exit 0 } } catch {} }; $fb = Join-Path $env:LOCALAPPDATA 'Ankama\Dofus-dofus3'; if (Test-Path (Join-Path $fb 'Dofus.exe')) { Write-Output $fb }"`) do set "DOFUS_DIR=%%D"

if not defined DOFUS_DIR (
    set /p "DOFUS_DIR=Colle le chemin du dossier contenant Dofus.exe : "
)

set "DOFUS_DIR=%DOFUS_DIR:"=%"
if exist "%DOFUS_DIR%\version.dll" (
    del /F /Q "%DOFUS_DIR%\version.dll"
    echo [OK] Supprime : %DOFUS_DIR%\version.dll
) else (
    echo [INFO] Aucun version.dll trouve dans %DOFUS_DIR%.
)

if exist "%DOFUS_DIR%\shared-engine-migrator.exe" (
    del /F /Q "%DOFUS_DIR%\shared-engine-migrator.exe"
)

if exist "%LOCALAPPDATA%\DofusSharedEngine" (
    rmdir /S /Q "%LOCALAPPDATA%\DofusSharedEngine"
    echo [OK] Cache nettoye : %LOCALAPPDATA%\DofusSharedEngine
)

echo.
echo Desinstallation terminee. Le client Dofus est revenu a l'etat d'origine.
echo.
pause
exit /b 0
