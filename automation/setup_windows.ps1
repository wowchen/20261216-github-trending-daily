#Requires -Version 5.1
<#
  GitHub Trending Daily - Windows workstation setup.
  Run from a normal PowerShell window after cloning the repository:
    powershell -ExecutionPolicy Bypass -File .\automation\setup_windows.ps1
  This script does not create scheduled tasks. Sync is triggered by the DSH plugin.
#>
[CmdletBinding()]
param(
  [switch]$SkipSync,
  [switch]$SkipFetch
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $RepoRoot

Write-Host ''
Write-Host 'GitHub Trending Daily - Windows setup' -ForegroundColor Cyan
Write-Host "Repository: $RepoRoot"
Write-Host ''

$git = Get-Command git -ErrorAction SilentlyContinue
if (-not $git) { throw 'Git was not found on PATH. Install Git for Windows, reopen PowerShell, then retry.' }
Write-Host "[1/6] git: $($git.Source)"

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command python3 -ErrorAction SilentlyContinue }
if (-not $python) { throw 'Python 3.9+ was not found on PATH. Install it from python.org and tick "Add python.exe to PATH", reopen PowerShell, then retry.' }
$pyExe = $python.Source
& $pyExe -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Python 3.9 or newer is required.' }
$pyVersion = & $pyExe -c "import platform; print(platform.python_version())"
Write-Host "[2/6] python: $pyExe ($pyVersion)"

if (-not (Test-Path (Join-Path $RepoRoot '.git'))) { throw 'Not a Git clone. Clone the repository first, then run this script inside it.' }
if (-not (Test-Path (Join-Path $RepoRoot 'automation\run.py'))) { throw 'automation\run.py is missing. Is this the project root?' }

# Local-only identity fallback; existing machine/user settings are never overwritten.
if ([string]::IsNullOrWhiteSpace((git config --local user.name))) { git config --local user.name 'wowchen' }
if ([string]::IsNullOrWhiteSpace((git config --local user.email))) { git config --local user.email '17822826+wowchen@users.noreply.github.com' }
git config --local core.autocrlf false
git config --local core.quotepath false
git config --local pull.ff only
Write-Host '[3/6] Git identity and line-ending settings are ready for this clone.'

$remote = git remote get-url origin 2>$null
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($remote)) {
  throw 'Git remote "origin" is missing. Add it with: git remote add origin https://github.com/wowchen/20261216-github-trending-daily.git'
}
Write-Host "[4/6] origin: $remote"

if (-not $SkipFetch) {
  Write-Host 'Fetching origin/main. If Git Credential Manager prompts, sign in with the GitHub account that can push to this repository.'
  git fetch --prune origin main
  if ($LASTEXITCODE -ne 0) { throw 'git fetch failed. Configure GitHub credentials for this Windows account (Git Credential Manager), then retry.' }
  $currentBranch = git rev-parse --abbrev-ref HEAD
  if ($currentBranch -ne 'main') { Write-Warning "Current branch is $currentBranch; switch to main with: git switch main" }
}

if (-not $SkipSync) {
  Write-Host '[5/6] Running one foreground sync through the shared automation entry point...'
  & $pyExe (Join-Path $RepoRoot 'automation\run.py') sync --trigger manual --json
  $syncExit = $LASTEXITCODE
  if ($syncExit -ne 0) {
    Write-Warning "Sync exited with code $syncExit. This is non-fatal if today's GitHub Trending was temporarily unavailable; inspect the JSON above and .logs\automation.log, then trigger again from DSH later."
  }
} else {
  Write-Host '[5/6] Sync skipped (SkipSync).'
}

Write-Host '[6/6] Verifying all immutable facts and regenerated tables...'
& $pyExe (Join-Path $RepoRoot 'automation\run.py') verify --json
if ($LASTEXITCODE -ne 0) { throw 'Data verification failed. Do not rely on the dashboard until this passes.' }

Write-Host ''
Write-Host 'Windows workstation is ready for DSH automation.' -ForegroundColor Green
Write-Host 'Final manual step in the DSH desktop app: open Plugins -> Add plugin (Add local plugin / directory) and choose:'
Write-Host "  $(Join-Path $RepoRoot 'plugin')"
Write-Host 'Then restart DSH once and open the dashboard. The plugin runs a sync on startup; later wakeups and window reactivation are detected automatically.'
Write-Host 'No Windows Scheduled Task is registered: the trigger is the DSH lifecycle itself.'
Write-Host 'If DSH uses a different Python path, set config.python on the github-trending-daily row in cordis.patch.yml.'
Write-Host ''
