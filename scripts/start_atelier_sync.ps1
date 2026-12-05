$ErrorActionPreference = 'Stop'
$atelierRoot = Split-Path -Parent $PSScriptRoot
$atelierState = Join-Path $atelierRoot '.local-tmp/atelier-phase31'
New-Item -ItemType Directory -Path $atelierState -Force | Out-Null
$atelierPidPath = Join-Path $atelierState 'worker-pid.json'
if (Test-Path -LiteralPath $atelierPidPath) {
    $atelierPrevious = Get-Content -LiteralPath $atelierPidPath -Raw | ConvertFrom-Json
    $atelierExisting = Get-CimInstance Win32_Process -Filter "ProcessId = $($atelierPrevious.pid)" -ErrorAction SilentlyContinue
    if ($atelierExisting -and $atelierExisting.CommandLine -match 'atelier_sync_worker.py') {
        Write-Output "Atelier sync worker is already running (PID $($atelierPrevious.pid))"
        exit 0
    }
}
$atelierPython = (Get-Command python -ErrorAction Stop).Source
$atelierWorker = Join-Path $atelierRoot 'scripts/atelier_sync_worker.py'
$atelierProcess = Start-Process -FilePath $atelierPython -ArgumentList @('-B', $atelierWorker) -WorkingDirectory $atelierRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $atelierState 'worker.stdout.log') -RedirectStandardError (Join-Path $atelierState 'worker.stderr.log')
@{ pid = $atelierProcess.Id; started_at = (Get-Date).ToUniversalTime().ToString('o') } | ConvertTo-Json | Set-Content -LiteralPath $atelierPidPath
Write-Output "Started Atelier sync worker (PID $($atelierProcess.Id))"
