# Starts every part of Sentinel for a demo, each in its own window, then
# reports whether each part answers. Run from this folder:
#   powershell -ExecutionPolicy Bypass -File .\start-sentinel.ps1
# Add -Tunnel to also open the Cloudflare tunnel in its own window first:
#   powershell -ExecutionPolicy Bypass -File .\start-sentinel.ps1 -Tunnel
param([switch]$Tunnel)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

function Test-Url($url) {
    try {
        $response = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 4
        return $response.StatusCode -lt 400
    } catch {
        return $false
    }
}

function Wait-Url($name, $url, $seconds) {
    for ($i = 0; $i -lt $seconds; $i += 2) {
        if (Test-Url $url) {
            Write-Host ("  OK    {0,-14} {1}" -f $name, $url) -ForegroundColor Green
            return $true
        }
        Start-Sleep -Seconds 2
    }
    Write-Host ("  FAIL  {0,-14} {1}" -f $name, $url) -ForegroundColor Red
    return $false
}

function Start-Window($title, $folder, $command) {
    $script = "`$host.UI.RawUI.WindowTitle = '$title'; Set-Location -LiteralPath '$folder'; $command"
    Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $script) | Out-Null
}

if ($Tunnel) {
    Write-Host "0/4 Cloudflare tunnel"
    # Before the backend starts, so the backend reads the new link from .env.
    if (Test-Url "http://127.0.0.1:8000/health") {
        Write-Host "  The backend is already running; restart it after the tunnel to use the new link." -ForegroundColor Yellow
    }
    & (Join-Path $root "start-tunnel.ps1")
}

Write-Host "1/4 Docker and n8n scheduler"
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    $desktop = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $desktop) { Start-Process $desktop }
    Write-Host "  Waiting for Docker Desktop..."
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 3
        docker info *> $null
        if ($LASTEXITCODE -eq 0) { break }
    }
}
& (Join-Path $root "n8n\ensure-workflow.ps1") | Out-Null

Write-Host "2/4 Backend (port 8000)"
if (-not (Test-Url "http://127.0.0.1:8000/health")) {
    Start-Window "Sentinel backend" (Join-Path $root "backend") ".\start.ps1"
}

Write-Host "3/4 Frontend (port 5173)"
if (-not (Test-Url "http://localhost:5173/")) {
    Start-Window "Sentinel frontend" (Join-Path $root "frontend") "npm run dev"
}

Write-Host "4/4 Demo pages (port 8765)"
if (-not (Test-Url "http://127.0.0.1:8765/")) {
    Start-Window "Demo page server" $root ".\backend\.venv\Scripts\python.exe .\demo\serve.py"
}

Write-Host ""
Write-Host "Checking each part:"
$ok = (Wait-Url "n8n" "http://127.0.0.1:5678/healthz" 60)
$ok = (Wait-Url "Backend" "http://127.0.0.1:8000/health" 90) -and $ok
$ok = (Wait-Url "Frontend" "http://localhost:5173/" 60) -and $ok
$ok = (Wait-Url "Demo pages" "http://127.0.0.1:8765/" 30) -and $ok

Write-Host ""
if ($ok) {
    Write-Host "Sentinel is ready. Open http://localhost:5173" -ForegroundColor Green
} else {
    Write-Host "Something did not start. See docs\REVIEW_DAY_RUNBOOK.md." -ForegroundColor Yellow
}
if (-not $Tunnel) {
    Write-Host "For the Cloudflare tunnel window, run this script with -Tunnel (or run start-tunnel.ps1)."
}
