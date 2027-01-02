$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$logDir = Join-Path $repoRoot 'logs'
$frontendDir = Join-Path $repoRoot 'system/frontend'

New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$logOut = Join-Path $logDir 'frontend-startup.log'
$logErr = Join-Path $logDir 'frontend-error.log'
Remove-Item -LiteralPath $logOut, $logErr -ErrorAction SilentlyContinue

$pnpm = Get-Command 'pnpm.cmd' -ErrorAction Stop
Start-Process -FilePath $pnpm.Source -ArgumentList @('dev') -WorkingDirectory $frontendDir -WindowStyle Minimized -RedirectStandardOutput $logOut -RedirectStandardError $logErr
