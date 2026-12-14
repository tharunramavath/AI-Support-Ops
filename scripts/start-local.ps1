<#
start-local.ps1 — Start the AI Support Operations stack WITHOUT Docker.

Starts ChromaDB (standalone native server) and the FastAPI backend as
background processes, and the Streamlit UI in the foreground so you can
watch its logs and Ctrl+C to stop it.

Redis is intentionally skipped: the app fails open (no poll cache, no
dedup, no rate limiting). Run scripts\stop-local.ps1 to stop the
background services, or press Ctrl+C in the UI window.

Usage:  powershell -File scripts\start-local.ps1
        # or:  .\scripts\start-local.ps1
#>
[CmdletBinding()]
param(
    [switch]$NoUi  # skip the foreground Streamlit UI (for automation/CI)
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv"
$PidFile = Join-Path $Root "data\.local-pids.txt"
New-Item -ItemType Directory -Path (Split-Path $PidFile) -Force | Out-Null

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

# ── Ports ─────────────────────────────────────────────────────────────────
$ChromaPort = 8000
$ApiPort    = 8080
$UiPort     = 8501

$started = @()

# ── 1. ChromaDB ───────────────────────────────────────────────────────────
if (Test-Port $ChromaPort) {
    Write-Host "[chromadb] already listening on $ChromaPort - skipping" -ForegroundColor DarkGray
} else {
    Write-Host "[chromadb] starting standalone server on port $ChromaPort ..." -ForegroundColor Cyan
    $chromaOut = Join-Path $Root "data\chroma-server.out.log"
    $chromaErr = Join-Path $Root "data\chroma-server.err.log"
    $chromaData = Join-Path $Root "data\chroma-server"
    $proc = Start-Process -FilePath (Join-Path $Venv "Scripts\chroma.exe") `
        -ArgumentList @("run", "--host", "127.0.0.1", "--port", "$ChromaPort", "--path", "`"$chromaData`"") `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $chromaOut `
        -RedirectStandardError $chromaErr `
        -WindowStyle Hidden -PassThru
    $started += $proc.Id
    Write-Host "  pid=$($proc.Id) log=$chromaOut / $chromaErr"
}

# ── 2. FastAPI ────────────────────────────────────────────────────────────
if (Test-Port $ApiPort) {
    Write-Host "[api]     already listening on $ApiPort - skipping" -ForegroundColor DarkGray
} else {
    Write-Host "[api] starting FastAPI on port $ApiPort ..." -ForegroundColor Cyan
    $apiOut = Join-Path $Root "data\api.out.log"
    $apiErr = Join-Path $Root "data\api.err.log"
    # Override Docker-only .env hostnames with the locally-running services.
    $env:CHROMA_HOST = "127.0.0.1"
    $env:CHROMA_PORT = "$ChromaPort"
    $env:REDIS_URL = "redis://127.0.0.1:6379/0"
    $proc = Start-Process -FilePath (Join-Path $Venv "Scripts\python.exe") `
        -ArgumentList @("-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "$ApiPort") `
        -WorkingDirectory $Root `
        -RedirectStandardOutput $apiOut `
        -RedirectStandardError $apiErr `
        -WindowStyle Hidden -PassThru
    $started += $proc.Id
    Write-Host "pid=$($proc.Id) log=$apiOut / $apiErr"
}

# Persist PIDs so stop-local.ps1 can kill exactly what we started.
$started | Set-Content $PidFile

# ── 3. Wait for readiness ────────────────────────────────────────────────
Write-Host ""
Write-Host "Waiting for ChromaDB + API to become ready ..." -ForegroundColor Cyan

$deadline = (Get-Date).AddMinutes(3)
$chromaOk = $false
$apiOk = $false

while ((Get-Date) -lt $deadline) {
    if (-not $chromaOk) {
        try {
            $null = Invoke-RestMethod -Uri "http://127.0.0.1:$ChromaPort/api/v2/heartbeat" -TimeoutSec 2
            $chromaOk = $true
            Write-Host "[chromadb] ready on $ChromaPort" -ForegroundColor Green
        } catch {}
    }
    if (-not $apiOk) {
        try {
            $r = Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/health" -TimeoutSec 2
            if ($r.status -eq "ok") {
                $apiOk = $true
                Write-Host "[api] ready on $ApiPort" -ForegroundColor Green
            }
        } catch {}
    }
    if ($chromaOk -and $apiOk) { break }
    Start-Sleep -Seconds 2
}

if (-not $chromaOk) { Write-Warning "ChromaDB did not become ready in time (will fall back to in-process mode)." }
if (-not $apiOk)    { Write-Warning "API did not become ready in time - check $apiErr." }

Write-Host ""
Write-Host "=== AI Support Operations (no Docker, no Redis) ===" -ForegroundColor Magenta
Write-Host "  API      http://localhost:$ApiPort"
Write-Host "  Swagger  http://localhost:$ApiPort/docs"
Write-Host "  UI       http://localhost:$UiPort   (starting in foreground ...)" -NoNewline:$false

# ── 4. Streamlit UI (foreground) ─────────────────────────────────────────
Write-Host ""
if ($NoUi) {
    Write-Host "Streamlit UI skipped (-NoUi). Start it manually when needed:"
    Write-Host "  .venv\Scripts\streamlit run ui\app.py"
    exit 0
}
Write-Host "Starting Streamlit UI (press Ctrl+C in this window to stop it)..."
& (Join-Path $Venv "Scripts\streamlit.exe") run (Join-Path $Root "ui\app.py") --server.headless true --server.port $UiPort