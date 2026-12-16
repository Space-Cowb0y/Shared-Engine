@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Installation de Shared-Engine pour Dofus 3

echo ========================================================
echo   Shared-Engine - Installation automatique (Dofus 3)
echo ========================================================
echo.

set "SRC_DLL=%~dp0version.dll"
if not exist "%SRC_DLL%" (
    echo [ERREUR] Fichier introuvable : %SRC_DLL%
    echo Place ce script dans le meme dossier que version.dll.
    echo.
    pause
    exit /b 1
)

tasklist /FI "IMAGENAME eq Dofus.exe" 2>nul | find /I "Dofus.exe" >nul
if not errorlevel 1 (
    echo [ATTENTION] Dofus.exe est actuellement ouvert.
    echo Ferme toutes tes fenetres Dofus puis relance cet installateur.
    echo.
    pause
    exit /b 1
)

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "$p = Join-Path $env:APPDATA 'zaap\repositories\production\dofus\dofus3\release.json'; if (Test-Path $p) { try { $j = Get-Content $p -Raw | ConvertFrom-Json; if ($j.location -and (Test-Path (Join-Path $j.location 'Dofus.exe'))) { Write-Output $j.location; exit 0 } } catch {} }; $fb = Join-Path $env:LOCALAPPDATA 'Ankama\Dofus-dofus3'; if (Test-Path (Join-Path $fb 'Dofus.exe')) { Write-Output $fb }"`) do set "DOFUS_DIR=%%D"

if not defined DOFUS_DIR (
    echo Impossible de detecter automatiquement le dossier Dofus 3.
    set /p "DOFUS_DIR=Colle le chemin du dossier contenant Dofus.exe : "
)

set "DOFUS_DIR=%DOFUS_DIR:"=%"
if not exist "%DOFUS_DIR%\Dofus.exe" (
    echo [ERREUR] Dofus.exe introuvable dans : %DOFUS_DIR%
    echo.
    pause
    exit /b 1
)

echo Dossier Dofus detecte : %DOFUS_DIR%
copy /Y "%SRC_DLL%" "%DOFUS_DIR%\version.dll" >nul
if errorlevel 1 (
    echo [ERREUR] Impossible de copier version.dll dans %DOFUS_DIR%.
    echo Verifie que Dofus est ferme et que tu as les droits d'ecriture.
    echo.
    pause
    exit /b 1
)

if exist "%DOFUS_DIR%\shared-engine-migrator.exe" (
    del /F /Q "%DOFUS_DIR%\shared-engine-migrator.exe" >nul 2>&1
)

echo.
echo [OK] Shared-Engine installe avec succes !
echo.
echo - Tu peux maintenant lancer tes comptes normalement via Ankama Launcher.
echo - Au premier lancement (ou apres une mise a jour Dofus), une petite fenetre
echo   d'adaptation automatique apparaitra une seule fois, puis le jeu demarrera.
echo.
pause
exit /b 0
