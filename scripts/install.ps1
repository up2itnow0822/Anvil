<#
.SYNOPSIS
Install and validate the Anvil bundle for a native Windows host.
#>
param(
  [ValidateSet("install","upgrade","uninstall","doctor")]
  [string]$Action = "install",
  [ValidateSet("antigravity","claude","cursor")]
  [string]$Target = "antigravity",
  [switch]$PurgeData
)

$ErrorActionPreference = "Stop"
$Target = $Target.ToLowerInvariant()
$SrcDir = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$HomeDir = $env:USERPROFILE
$ModuleRunner = "import os, runpy, sys; root = sys.argv.pop(1); os.environ['PLUGIN_ROOT'] = root; sys.path.insert(0, root); runpy.run_module(sys.argv.pop(1), run_name='__main__')"
$Utf8NoBom = [Text.UTF8Encoding]::new($false)

switch ($Target) {
  "antigravity" {
    $DestDir = Join-Path $HomeDir ".gemini\config\plugins\anvil"
    $DataDir = Join-Path $HomeDir ".gemini\antigravity\plugin_data\anvil"
    $Manifest = ".antigravity-plugin/plugin.json"
    $McpFile = "mcp_config.json"
    $ServerName = "core"
    $HooksFile = "hooks.json"
    $HooksGroup = "anvil-hooks"
  }
  "claude" {
    $DestDir = Join-Path $HomeDir ".claude\plugins\local\anvil"
    $DataDir = Join-Path $HomeDir ".claude\plugin_data\anvil"
    $Manifest = ".claude-plugin/plugin.json"
    $McpFile = ".mcp.json"
    $ServerName = "anvil"
    $HooksFile = "hooks/hooks.json"
    $HooksGroup = "hooks"
  }
  "cursor" {
    $DestDir = Join-Path $HomeDir ".cursor\plugins\anvil"
    $DataDir = Join-Path $HomeDir ".cursor\plugin_data\anvil"
    $Manifest = ".cursor-plugin/plugin.json"
    $McpFile = "mcp.json"
    $ServerName = "anvil"
    $HooksFile = "platform/cursor/hooks.json"
    $HooksGroup = "hooks"
  }
}

if ($Action -eq "uninstall") {
  if (Test-Path -LiteralPath $DestDir) { Remove-Item -LiteralPath $DestDir -Recurse -Force }
  if ($PurgeData -and (Test-Path -LiteralPath $DataDir)) { Remove-Item -LiteralPath $DataDir -Recurse -Force }
  Write-Output "anvil ($Target): uninstalled."
  exit 0
}

function Find-AnvilPython {
  $Check = "import sys; sys.exit('Python 3.9+ required') if sys.version_info < (3, 9) else print(sys.executable)"
  $Candidates = @(
    @{ Path = $env:ANVIL_PYTHON; Flags = @() }
    @{ Path = (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue).Source; Flags = @() }
    @{ Path = (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue).Source; Flags = @("-3") }
  )
  foreach ($Candidate in $Candidates) {
    $Exe = $Candidate.Path
    if (-not $Exe -or -not (Test-Path -LiteralPath $Exe -PathType Leaf)) { continue }
    $Flags = $Candidate.Flags
    $Result = & $Exe @Flags -I -X utf8 -c $Check 2>$null
    if ($LASTEXITCODE -eq 0 -and $Result) { return [string]$Result }
  }
  throw "Anvil requires Python 3.9+."
}

function Invoke-AnvilDoctor([string]$Root, [string]$State) {
  $PreviousPython = $env:ANVIL_PYTHON
  $PreviousData = $env:ANVIL_DATA_DIR
  try {
    $env:ANVIL_PYTHON = $Python
    $env:ANVIL_DATA_DIR = $State
    $Output = & $Python -I -B -X utf8 -u -c $ModuleRunner $Root server.cli doctor --cwd $Root --data-dir $State
    $Code = $LASTEXITCODE
    $Verifier = Join-Path $PSScriptRoot "verify_doctor.py"
    $Report = ($Output -join "`n") | & $Python -I -B -X utf8 $Verifier $Target $Root $State $Code
    return @{ Code = $LASTEXITCODE; Output = $Report }
  }
  finally {
    $env:ANVIL_PYTHON = $PreviousPython
    $env:ANVIL_DATA_DIR = $PreviousData
  }
}

$ExcludedSourcePaths = @(
  $DestDir
  $DataDir
  (Join-Path $SrcDir "dist")
  (Join-Path $SrcDir "tests\analyzers\node_modules")
)

function Copy-AnvilFiles([string]$Source, [string]$Destination) {
  $Excluded = ".git", "__pycache__", ".pytest_cache", ".ruff_cache", "uat"
  [IO.Directory]::CreateDirectory($Destination) | Out-Null
  foreach ($Item in Get-ChildItem -LiteralPath $Source -Force) {
    if ($Item.Name -in $Excluded -or $Item.Name -like ".anvil-install-*" -or $Item.Name -like "*.pyc") { continue }
    if ($Item.FullName -in $ExcludedSourcePaths -or ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
    $Path = Join-Path $Destination $Item.Name
    if ($Item.PSIsContainer) { Copy-AnvilFiles $Item.FullName $Path }
    else { [IO.File]::Copy($Item.FullName, $Path) }
  }
}

function Save-AnvilJson([string]$Path, $Document) {
  $Json = ConvertTo-Json -InputObject $Document -Depth 16
  [IO.File]::WriteAllText($Path, $Json + [Environment]::NewLine, $Utf8NoBom)
}

function Set-AnvilMcp([string]$Bundle) {
  $Path = Join-Path $Bundle $McpFile
  $Json = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
  $Server = $Json.mcpServers.$ServerName
  $Server.command = $Python
  $Server.args = @("-I", "-B", "-X", "utf8", "-u", "-c", $ModuleRunner, $DestDir, "server.mcp_server", "--data-dir", $DataDir)
  Save-AnvilJson $Path $Json
}

function Set-AnvilHooks([string]$Bundle) {
  $Path = Join-Path $Bundle $HooksFile
  $Json = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
  $CmdPath = Join-Path $DestDir "scripts\run-hook.cmd"
  $Suffix = ""
  if ($Target -eq "antigravity") {
    $Prefix = 'call "{0}" --installed-runtime "{1}" "{2}"' -f $CmdPath, $Python, $DataDir
  }
  else {
    $SafePython = $Python.Replace("'", "''")
    $SafeData = $DataDir.Replace("'", "''")
    $SafeCmd = $CmdPath.Replace("'", "''")
    $Prefix = '& ''{0}'' --installed-runtime ''{1}'' ''{2}''' -f $SafeCmd, $SafePython, $SafeData
    $Suffix = '; exit $LASTEXITCODE'
  }
  $Events = @{
    SessionStart = "session-start"; PreInvocation = "pre-invocation"; PreToolUse = "pre-tool-use"
    PostToolUse = "post-tool-use"; Stop = "stop"
    beforeShellExecution = "pre-tool-use"; afterFileEdit = "post-tool-use"
  }
  $Updated = 0
  foreach ($Event in $Json.$HooksGroup.PSObject.Properties) {
    $Step = $Events[$Event.Name]
    if (-not $Step) { continue }
    foreach ($Item in $Event.Value) {
      $Hooks = if ($Item.hooks) { $Item.hooks } else { @($Item) }
      foreach ($Hook in $Hooks) {
        if (-not $Hook.command) { continue }
        $Hook.command = "$Prefix $Step --platform $Target$Suffix"
        if ($Target -eq "claude") { $Hook | Add-Member -NotePropertyName shell -NotePropertyValue powershell -Force }
        $Updated++
      }
    }
  }
  if ($Updated -eq 0) { throw "No Anvil hooks in $HooksFile." }
  Save-AnvilJson $Path $Json
}

function Test-RetainedAnvilState {
  $Database = Join-Path $DataDir "state.sqlite"
  if (-not (Test-Path -LiteralPath $Database)) { return }
  $Check = @'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from server.engines.doctor import verify_retained_state
verify_retained_state(Path(sys.argv[2]))
'@
  & $Python -I -B -X utf8 -c $Check $Staging $DataDir
  if ($LASTEXITCODE -ne 0) { throw "Anvil could not verify retained SQLite state." }
}

if ($Action -eq "doctor" -and -not (Test-Path -LiteralPath (Join-Path $DestDir "server\cli.py") -PathType Leaf)) {
  @{
    status = "fail"
    host = $Target
    plugin_root = $DestDir
    error = "Anvil is not installed or is missing server/cli.py."
  } | ConvertTo-Json
  exit 1
}
$Python = Find-AnvilPython
if ($Action -eq "doctor") {
  $Probe = Invoke-AnvilDoctor $DestDir $DataDir
  $Probe.Output | Write-Output
  exit $Probe.Code
}

$Parent = Split-Path -Parent $DestDir
$WorkDir = Join-Path $Parent (".anvil-install-" + [Guid]::NewGuid().ToString("N"))
$Staging = Join-Path $WorkDir "anvil"
$Backup = Join-Path $WorkDir "previous"
$Activated = $false
try {
  Copy-AnvilFiles $SrcDir $Staging
  $Plugin = Get-Content -LiteralPath (Join-Path $Staging $Manifest) -Raw -Encoding UTF8 | ConvertFrom-Json
  if ($Plugin.name -ne "anvil" -or -not $Plugin.version) { throw "Invalid Anvil plugin manifest: $Manifest" }
  Set-AnvilMcp $Staging
  Set-AnvilHooks $Staging
  Test-RetainedAnvilState
  $Probe = Invoke-AnvilDoctor $Staging (Join-Path $WorkDir "doctor-data")
  if ($Probe.Code -ne 0) {
    $Probe.Output | Write-Output
    throw "Anvil staged bundle failed doctor."
  }
  [IO.Directory]::CreateDirectory($DataDir) | Out-Null
  if (Test-Path -LiteralPath $DestDir) { [IO.Directory]::Move($DestDir, $Backup) }
  [IO.Directory]::Move($Staging, $DestDir)
  $Activated = $true
}
finally {
  if ((-not $Activated) -and (Test-Path -LiteralPath $Backup)) {
    [IO.Directory]::Move($Backup, $DestDir)
  }
  if (Test-Path -LiteralPath $WorkDir) { Remove-Item -LiteralPath $WorkDir -Recurse -Force }
}
Write-Output "anvil ($Target): installed for Windows at $DestDir"
