$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$logDir = Join-Path $repoRoot 'logs'
$backendDir = Join-Path $repoRoot 'system/backend'

New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$logOut = Join-Path $logDir 'backend-startup.log'
$logErr = Join-Path $logDir 'backend-error.log'
Remove-Item -LiteralPath $logOut, $logErr -ErrorAction SilentlyContinue

$maven = Get-Command 'mvn.cmd' -ErrorAction Stop
Start-Process -FilePath $maven.Source -ArgumentList @('-B', 'spring-boot:run') -WorkingDirectory $backendDir -WindowStyle Minimized -RedirectStandardOutput $logOut -RedirectStandardError $logErr
