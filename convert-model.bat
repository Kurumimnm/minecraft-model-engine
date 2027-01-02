@echo off
rem Drag a .glb, .gltf, .obj or .blend onto this file, or double-click it.
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0" || exit /b 1
set "ENVPY=%~dp0.venv\Scripts\python.exe"
if exist "%ENVPY%" goto ready

set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python 3.11 or newer is needed. Get it from https://www.python.org/downloads/ and run this again.
  goto failed
)
echo First run: preparing the converter. This takes a few minutes and needs the internet.
%PY% -m venv "%~dp0.venv" || goto failed

:ready
"%ENVPY%" -c "import model_factory, scipy, PIL, yaml, jsonschema" >nul 2>nul
if errorlevel 1 "%ENVPY%" -m pip install --disable-pip-version-check -q -e "%~dp0tools\model_factory" || goto failed
"%ENVPY%" -m model_factory make --ask %*
set "CODE=%ERRORLEVEL%"
if not defined MODEL_FACTORY_NO_PAUSE pause
exit /b %CODE%

:failed
echo Could not prepare the converter. See the messages above.
if not defined MODEL_FACTORY_NO_PAUSE pause
exit /b 1
