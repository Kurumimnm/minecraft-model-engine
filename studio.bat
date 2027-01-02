@echo off
rem Double-click this file to open Model Studio.
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0" || exit /b 1
set "TEST=import sys, scipy, PIL, yaml, jsonschema, soundfile; from model_factory import machine, studio; sys.exit(not machine.describe()['can_generate'])"
set "ENVPY=%~dp0.venv\Scripts\python.exe"
if exist "%ENVPY%" "%ENVPY%" -c "%TEST%" >nul 2>nul && goto ready
if exist "%ENVPY%" "%ENVPY%" -m pip install --disable-pip-version-check -q -e "%~dp0tools\model_factory" >nul 2>nul
if exist "%ENVPY%" "%ENVPY%" -c "%TEST%" >nul 2>nul && goto ready
set "ENVPY=%~dp0.venv-studio\Scripts\python.exe"
if exist "%ENVPY%" "%ENVPY%" -c "%TEST%" >nul 2>nul && goto ready

echo First run: preparing. This takes about five minutes and needs the internet.
if exist "%ENVPY%" goto install
set "PY="
rem the bpy module exists for Python 3.13 only
py -3.13 -c "import sys" >nul 2>nul && set "PY=py -3.13"
if not defined PY python -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>nul && set "PY=python"
if not defined PY py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python 3.13 is needed. Get it from https://www.python.org/downloads/ and run this again.
  goto failed
)
%PY% -m venv "%~dp0.venv-studio" || goto failed

:install
"%ENVPY%" -m pip install --disable-pip-version-check -q -e "%~dp0tools\model_factory" || goto failed
"%ENVPY%" -c "%TEST%" >nul 2>nul && goto ready
"%ENVPY%" -m pip install --disable-pip-version-check -q bpy
"%ENVPY%" -c "%TEST%" >nul 2>nul && goto ready
echo Blender is needed for the modelling. Install it from https://www.blender.org/download/ or install Python 3.13, delete .venv-studio and run this again.
goto failed

:ready
"%ENVPY%" -m model_factory studio %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" if not defined MODEL_FACTORY_NO_PAUSE pause
exit /b %CODE%

:failed
if not defined MODEL_FACTORY_NO_PAUSE pause
exit /b 1
