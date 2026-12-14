@echo off
setlocal DisableDelayedExpansion
for %%I in ("%~dp0..") do set "PLUGIN_ROOT=%%~fI"
set "_ANVIL_EXE=%ANVIL_PYTHON%"
set "_ANVIL_FLAGS="
if defined _ANVIL_EXE if exist "%_ANVIL_EXE%" goto run
where.exe python.exe >nul 2>&1
if not errorlevel 1 goto python
where.exe py.exe >nul 2>&1
if not errorlevel 1 goto launcher
if "%_ANVIL_WINDOWS_MODULE%"=="server.hook_engine" (
  echo {}
  exit /b 0
)
echo anvil: Python 3.9+ not found 1>&2
exit /b 1

:python
set "_ANVIL_EXE=python.exe"
goto run

:launcher
set "_ANVIL_EXE=py.exe"
set "_ANVIL_FLAGS=-3"

:run
"%_ANVIL_EXE%" %_ANVIL_FLAGS% -I -B -X utf8 -u -c "import os,runpy,sys;sys.path.insert(0,os.environ['PLUGIN_ROOT']);runpy.run_module(os.environ['_ANVIL_WINDOWS_MODULE'],run_name='__main__')" %*
exit /b %ERRORLEVEL%
