@echo off
setlocal DisableDelayedExpansion
set "_ANVIL_WINDOWS_MODULE=server.hook_engine"
if "%~1"=="--installed-runtime" goto installed
call "%~dp0run-python.cmd" %*
exit /b %ERRORLEVEL%

:installed
set "ANVIL_PYTHON=%~2"
set "PLUGIN_DATA=%~3"
call "%~dp0run-python.cmd" "%~4" --platform "%~6"
exit /b %ERRORLEVEL%
