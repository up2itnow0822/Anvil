@echo off
setlocal DisableDelayedExpansion
set "_ANVIL_WINDOWS_MODULE=server.cli"
call "%~dp0run-python.cmd" %*
exit /b %ERRORLEVEL%
