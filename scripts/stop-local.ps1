<#
stop-local.ps1 — Stop the background services started by start-local.ps1.

Kills the PIDs recorded in data\.local-pids.txt (ChromaDB + API). As a
safety net it also stops any listener on the project ports unless told not
to. The Streamlit UI runs in a foreground terminal, so stop it with Ctrl+C.

Usage:  powershell -File scripts\stop-local.ps1
#>
[CmdletBinding()]
param(
    [switch]$SkipPorts  # don't fall back to port-based cleanup
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$PidFile = Join-Path $Root "data\.local-pids.txt"
$Ports = 8000, 8080

# ── 1. Kill recorded PIDs ────────────────────────────────────────────────
$killed = @()
if (Test-Path $PidFile) {
    foreach ($procId in Get-Content $PidFile) {
        $procId = $procId.Trim()
        if ($procId -and -not $killed.Contains($procId)) {
            try {
                Stop-Process -Id $procId -Force -ErrorAction Stop
                Write-Host "stopped pid=$procId" -ForegroundColor Green
                $killed += $procId
            } catch {
                Write-Host "pid=$procId not running (already stopped?)" -ForegroundColor DarkGray
                $killed += $procId
            }
        }
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
} else {
    Write-Host "No PID file found - falling back to port-based cleanup" -ForegroundColor DarkGray
}

# ── 2. Fallback: kill any listener on the project ports ──────────────────
if (-not $SkipPorts) {
    foreach ($port in $Ports) {
        $conns = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
        foreach ($c in $conns) {
            if ($killed.Contains("$($c.OwningProcess)")) { continue }
            try {
                Stop-Process -Id $c.OwningProcess -Force -ErrorAction Stop
                Write-Host "stopped pid=$($c.OwningProcess) (port $port)" -ForegroundColor Green
            } catch {
                Write-Warning "could not stop pid=$($c.OwningProcess) on port $port"
            }
        }
    }
}

Write-Host ""
Write-Host "Background services stopped. (Streamlit UI: close its window or Ctrl+C.)" -ForegroundColor Magenta