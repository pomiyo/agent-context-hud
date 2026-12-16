# Agent Context HUD installer for Windows (PowerShell 5+).
#
#   From a checkout:   powershell -ExecutionPolicy Bypass -File install.ps1
#   One line:          irm https://raw.githubusercontent.com/pomiyo/agent-context-hud/main/install.ps1 | iex
#
# Options (environment variables):
#   AGENT_CONTEXT_HUD_SOURCE  pip/uv source to install (default: this checkout, else the GitHub repo)
#   AGENT_CONTEXT_HUD_YES=1   answer yes to every question (non-interactive)
$ErrorActionPreference = "Stop"

# A source archive, so installing needs neither git nor a GitHub login.
$RepoUrl = "agent-context-hud @ https://github.com/pomiyo/agent-context-hud/archive/refs/heads/main.tar.gz"
$Src = $env:AGENT_CONTEXT_HUD_SOURCE
if (-not $Src) {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "pyproject.toml"))) { $Src = $PSScriptRoot }
    else { $Src = $RepoUrl }
}

function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Say "Installing uv (Python package manager from astral.sh)"
    powershell -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

# uv's managed Pythons ship with Tk, so the window works without extra installs.
Say "Installing agent-context-hud from $Src"
uv tool install --force --reinstall --refresh --python 3.12 "$Src"

$BinDir = (uv tool dir --bin) 2>$null
if (-not $BinDir) { $BinDir = "$env:USERPROFILE\.local\bin" }
$Hud = Join-Path $BinDir "context-hud.exe"
if (-not (Test-Path $Hud)) { $Hud = "context-hud" }

Say "Connecting your agents"
if ($env:AGENT_CONTEXT_HUD_YES -eq "1" -or -not [Environment]::UserInteractive) { & $Hud setup all --yes }
else { & $Hud setup all }

Say "Starting the HUD"
& $Hud start
Write-Host ""
& $Hud doctor
Write-Host ""
Write-Host "Done. Commands: context-hud start | stop | status | doctor | setup | uninstall"
if (-not ($env:Path -split ";" | Where-Object { $_ -eq $BinDir })) {
    Write-Host "Add $BinDir to your PATH (or run: uv tool update-shell) to use 'context-hud' directly."
}
