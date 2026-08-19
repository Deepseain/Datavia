# Windows native launcher for DS4 (equivalent of scripts/start.sh).
# Prerequisites: uv sync --group dev  and  pnpm --dir frontend install
$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeRoot = Join-Path $projectRoot ".runtime"
$logRoot = Join-Path $runtimeRoot "logs"
New-Item -ItemType Directory -Force -Path $logRoot | Out-Null

$apiPort = if ($env:NORTHLIGHT_API_PORT) { [int]$env:NORTHLIGHT_API_PORT } else { 8000 }
$webPort = if ($env:NORTHLIGHT_WEB_PORT) { [int]$env:NORTHLIGHT_WEB_PORT } else { 5173 }
$apiUrl = "http://127.0.0.1:$apiPort"
$webUrl = "http://127.0.0.1:$webPort"

$env:NO_PROXY = "127.0.0.1,localhost"
$env:no_proxy = $env:NO_PROXY

function Test-Http($url) {
    & curl.exe --noproxy "*" -fsS -o NUL $url 2>$null
    return ($LASTEXITCODE -eq 0)
}

# --- backend ---
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Backend venv not found. Run: uv sync --group dev"
}
if (Test-Http "$apiUrl/api/health") {
    Write-Host "API already running at $apiUrl"
} else {
    $apiProc = Start-Process -FilePath $python `
        -ArgumentList "scripts\serve_api.py", "--host", "0.0.0.0", "--port", "$apiPort" `
        -WorkingDirectory $projectRoot `
        -RedirectStandardOutput (Join-Path $logRoot "api.log") `
        -RedirectStandardError (Join-Path $logRoot "api.err.log") `
        -PassThru -WindowStyle Hidden
    Set-Content -Path (Join-Path $runtimeRoot "api.pid") -Value $apiProc.Id
    $ready = $false
    foreach ($i in 1..120) {
        if (Test-Http "$apiUrl/api/health") { $ready = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $ready) {
        throw "API did not become ready. Inspect $logRoot\api.err.log"
    }
    Write-Host "API ready at $apiUrl/api/health"
}

# --- frontend ---
$viteJs = Join-Path $projectRoot "frontend\node_modules\vite\bin\vite.js"
if (-not (Test-Path $viteJs)) {
    throw "Frontend dependencies missing. Run: pnpm --dir frontend install"
}
if (Test-Http $webUrl) {
    Write-Host "Web UI already running at $webUrl"
} else {
    $env:VITE_API_PROXY = $apiUrl
    $node = (Get-Command node).Source
    $webProc = Start-Process -FilePath $node `
        -ArgumentList "node_modules\vite\bin\vite.js", "--host", "0.0.0.0", "--port", "$webPort", "--strictPort" `
        -WorkingDirectory (Join-Path $projectRoot "frontend") `
        -RedirectStandardOutput (Join-Path $logRoot "web.log") `
        -RedirectStandardError (Join-Path $logRoot "web.err.log") `
        -PassThru -WindowStyle Hidden
    Set-Content -Path (Join-Path $runtimeRoot "web.pid") -Value $webProc.Id
    $ready = $false
    foreach ($i in 1..120) {
        if (Test-Http $webUrl) { $ready = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $ready) {
        throw "Web UI did not become ready. Inspect $logRoot\web.err.log"
    }
    Write-Host ""
    Write-Host "DS4 is ready at $webUrl (LAN: http://<LAN-IP>:$webPort)"
}
