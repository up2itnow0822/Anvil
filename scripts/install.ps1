<#
.SYNOPSIS
Anvil Windows installer: copies plugin bundle, rewrites MCP/hook shims to .cmd, and verifies Python 3.9+.
#>
param(
  [ValidateSet("install","upgrade","uninstall","doctor")]
  [string]$Action = "install",
  [ValidateSet("antigravity","claude","cursor")]
  [string]$Target = "antigravity",
  [switch]$PurgeData
)

$ErrorActionPreference = "Stop"
$SrcDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$HomeDir = $env:USERPROFILE

switch ($Target) {
  "antigravity" {
    $DestDir = Join-Path $HomeDir ".gemini\config\plugins\anvil"
    $DataDir = Join-Path $HomeDir ".gemini\antigravity\plugin_data\anvil"
  }
  "claude" {
    $DestDir = Join-Path $HomeDir ".claude\plugins\local\anvil"
    $DataDir = Join-Path $HomeDir ".claude\plugin_data\anvil"
  }
  "cursor" {
    $DestDir = Join-Path $HomeDir ".cursor\plugins\anvil"
    $DataDir = Join-Path $HomeDir ".cursor\plugin_data\anvil"
  }
}

if ($Action -eq "uninstall") {
  if (Test-Path $DestDir) { Remove-Item -Recurse -Force $DestDir }
  if ($PurgeData -and (Test-Path $DataDir)) { Remove-Item -Recurse -Force $DataDir }
  Write-Output "anvil ($Target): uninstalled."
  exit 0
}

if ($Action -eq "doctor") {
  $py = if (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { "python" }
  $env:PLUGIN_ROOT = if (Test-Path $DestDir) { $DestDir } else { $SrcDir }
  $env:PLUGIN_DATA = $DataDir
  $env:PYTHONPATH = $env:PLUGIN_ROOT
  if ($py -eq "py") { & py -3 -m server.cli doctor --cwd $env:PLUGIN_ROOT --data-dir $DataDir }
  else { & python -m server.cli doctor --cwd $env:PLUGIN_ROOT --data-dir $DataDir }
  exit $LASTEXITCODE
}

New-Item -ItemType Directory -Force -Path (Split-Path $DestDir), $DataDir | Out-Null
$Staging = "$DestDir.staging.$PID"
if (Test-Path $Staging) { Remove-Item -Recurse -Force $Staging }
Copy-Item -Recurse -Force $SrcDir $Staging
Get-ChildItem -Path $Staging -Include ".git","__pycache__","uat" -Recurse -Force | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# Rewrite POSIX shims to Windows cmd.exe / .cmd shims
$mcpPath = Join-Path $Staging "mcp_config.json"
$mcp = Get-Content $mcpPath -Raw | ConvertFrom-Json
$mcp.mcpServers.core.command = "cmd.exe"
$mcp.mcpServers.core.args = @("/c", '${PLUGIN_ROOT}\scripts\run-mcp.cmd', "--data-dir", '${PLUGIN_DATA}')
$mcp | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 $mcpPath

$hooksPath = Join-Path $Staging "hooks.json"
$hooksRaw = (Get-Content $hooksPath -Raw).Replace("./scripts/run-hook.sh", ".\\scripts\\run-hook.cmd")
$null = $hooksRaw | ConvertFrom-Json
Set-Content -Encoding UTF8 $hooksPath $hooksRaw

if (Test-Path $DestDir) { Remove-Item -Recurse -Force $DestDir }
Move-Item $Staging $DestDir
Write-Output "anvil ($Target): installed for Windows at $DestDir"
