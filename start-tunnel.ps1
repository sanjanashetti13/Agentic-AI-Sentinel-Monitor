# Opens a Cloudflare quick tunnel to the backend in its own PowerShell window,
# waits for the public link, and writes it into GMAIL_WEBHOOK_URL in
# backend\.env (the existing token is kept). Run it before the backend starts,
# or restart the backend afterwards, so the backend reads the new link.
#   powershell -ExecutionPolicy Bypass -File .\start-tunnel.ps1
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$cloudflared = "C:\Program Files (x86)\cloudflared\cloudflared.exe"
if (-not (Test-Path $cloudflared)) {
    $found = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($null -eq $found) { throw "cloudflared is not installed." }
    $cloudflared = $found.Source
}

$log = Join-Path $env:TEMP "sentinel-tunnel.log"
if (Test-Path $log) { Remove-Item $log -Force }

$command = "`$host.UI.RawUI.WindowTitle = 'Cloudflare tunnel'; " +
    "& '$cloudflared' tunnel --url http://localhost:8000 --logfile '$log'"
Start-Process powershell -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-Command", $command) | Out-Null

Write-Host "Waiting for the Cloudflare link..."
$link = $null
for ($i = 0; $i -lt 45 -and -not $link; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Path $log) {
        $match = Select-String -Path $log -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" | Select-Object -First 1
        if ($match) { $link = $match.Matches[0].Value }
    }
}
if (-not $link) {
    Write-Host "No link yet. Read it from the 'Cloudflare tunnel' window." -ForegroundColor Yellow
    exit 1
}

$envFile = Join-Path $root "backend\.env"
$lines = Get-Content -LiteralPath $envFile
$updated = $false
$lines = $lines | ForEach-Object {
    if ($_ -match '^GMAIL_WEBHOOK_URL=https?://[^/]+(/.*)$') {
        $updated = $true
        "GMAIL_WEBHOOK_URL=$link$($Matches[1])"
    } else { $_ }
}
if ($updated) {
    [System.IO.File]::WriteAllLines($envFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Updated GMAIL_WEBHOOK_URL in backend\.env" -ForegroundColor Green
} else {
    Write-Host "GMAIL_WEBHOOK_URL not found in backend\.env; left it unchanged." -ForegroundColor Yellow
}
Write-Host "Tunnel link: $link" -ForegroundColor Green
Write-Host "Health check through the tunnel: $link/health"
