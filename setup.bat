@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

rem  Installation de INFOS FICHIER : vérifie Python 3.9+, crée ou répare .venv.
rem  Aucun paquet pip n'est requis : le script n'utilise que la bibliothèque standard.
rem  setup.bat              : double-clic, la fenêtre reste ouverte à la fin
rem  setup.bat --no-pause   : utilisé par run.bat

set "PAUSE_FIN=1"
if /i "%~1"=="--no-pause" set "PAUSE_FIN="
set "RC=0"
set "PYEXE="

echo.
echo   ==== Installation de INFOS FICHIER ====
echo.

rem ---- 1. Python 3.9 ou plus récent ----
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PYEXE=py -3"
if defined PYEXE goto :python_ok
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PYEXE=python"
if defined PYEXE goto :python_ok
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && set "PYEXE=python3"
if defined PYEXE goto :python_ok

echo   [ERREUR] Python 3.9 ou plus récent est introuvable, ou la version installée est trop ancienne.
echo            Installe-le avec :   winget install Python.Python.3.13
echo            ou depuis https://www.python.org/downloads/  -  coche « Add python.exe to PATH »
echo            puis ferme cette fenêtre et relance setup.bat.
set "RC=1"
goto :fin

:python_ok
set "PYVER="
for /f "delims=" %%V in ('%PYEXE% -c "import sys; print(sys.version.split()[0])"') do set "PYVER=%%V"
echo   [OK] Python %PYVER%  -  commande : %PYEXE%

rem ---- 2. Environnement .venv : créé s'il manque, recréé s'il est cassé ou trop ancien ----
if not exist ".venv\Scripts\python.exe" goto :creer_venv
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1 && goto :venv_ok
echo   [INFO] .venv est abîmé ou trop ancien : il est recréé.
rmdir /s /q ".venv"

:creer_venv
if exist ".venv" rmdir /s /q ".venv"
echo   [...] Création de l'environnement .venv
%PYEXE% -m venv ".venv"
if errorlevel 1 goto :venv_echec
if not exist ".venv\Scripts\python.exe" goto :venv_echec
".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
if errorlevel 1 goto :venv_echec

:venv_ok
echo   [OK] Environnement .venv prêt

rem ---- 3. Bibliothèque standard uniquement ----
echo   [OK] Aucun paquet pip à installer : fichier_infos.py n'utilise que la bibliothèque standard.
echo        pytest (optionnel, pour les tests) : .venv\Scripts\python.exe -m pip install pytest
echo.
echo   Installation terminée. Lance run.bat - double-clic, ou glisse un fichier dessus.
goto :fin

:venv_echec
echo   [ERREUR] Impossible de créer l'environnement .venv. Vérifie que le dossier n'est pas en lecture seule.
set "RC=1"
goto :fin

:fin
echo.
if defined PAUSE_FIN pause
exit /b %RC%
