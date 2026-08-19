# Stops the DS4 backend/frontend started by start.ps1 (kills process trees by recorded PID).
$ErrorActionPreference = "Stop"
$runtimeRoot = Join-Path (Split-Path -Parent $PSScriptRoot) ".runtime"

foreach ($name in @("web", "api")) {
    $pidFile = Join-Path $runtimeRoot "$name.pid"
    if (-not (Test-Path $pidFile)) { continue }
    $recordedId = Get-Content $pidFile | Select-Object -First 1
    try {
        Get-Process -Id $recordedId -ErrorAction Stop | Out-Null
        & taskkill /PID $recordedId /T /F | Out-Null
        Write-Host "Stopped $name (pid $recordedId)"
    } catch {
        Write-Host "$name (pid $recordedId) is not running"
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
}
Write-Host "DS4 stopped. Runtime data under $runtimeRoot is preserved."
