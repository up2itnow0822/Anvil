@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "PLUGIN_DIR=%%~fI"
if not defined PLUGIN_ROOT set "PLUGIN_ROOT=%PLUGIN_DIR%"
set "PYTHONPATH=%PLUGIN_ROOT%;%PYTHONPATH%"
where py >nul 2>&1 && (
  py -3 -u -m server.mcp_server %*
  exit /b %ERRORLEVEL%
)
where python >nul 2>&1 && (
  python -u -m server.mcp_server %*
  exit /b %ERRORLEVEL%
)
echo {"error":"python3 not found"} 1>&2
exit /b 1
