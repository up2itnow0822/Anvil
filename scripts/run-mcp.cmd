@echo off
setlocal DisableDelayedExpansion
set "_ANVIL_WINDOWS_MODULE=server.mcp_server"
call "%~dp0run-python.cmd" %*
exit /b %ERRORLEVEL%
