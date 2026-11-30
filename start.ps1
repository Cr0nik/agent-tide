<#
.SYNOPSIS
    Agent Tide — Autoconfigura no 1º uso e inicia backend FastAPI (8420) + frontend Vite (5173).
#>
param(
    [int]$BackendPort = 8420,
    [int]$FrontendPort = 5173,
    [switch]$NoBrowser,
    [switch]$SkipAutoSetup
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$FrontendDir = Join-Path $RepoRoot "frontend"
$NodeModules = Join-Path $FrontendDir "node_modules"

if (-not $SkipAutoSetup -and ((-not (Test-Path $VenvPython)) -or (-not (Test-Path $NodeModules)))) {
    Write-Host "Primeiro uso detectado — executando autoconfiguração completa (setup.ps1)..." -ForegroundColor Cyan
    & (Join-Path $RepoRoot "setup.ps1") -NonInteractive
}

if (-not (Test-Path $VenvPython)) {
    Write-Error "Ambiente .venv não encontrado. Execute .\setup.ps1 primeiro."
    exit 1
}
if (-not (Test-Path $NodeModules)) {
    Write-Error "frontend/node_modules não encontrado. Execute .\setup.ps1 primeiro."
    exit 1
}

Write-Host "Iniciando Agent Tide..." -ForegroundColor Cyan
Write-Host "  Backend : http://127.0.0.1:$BackendPort" -ForegroundColor DarkGray
Write-Host "  Frontend: http://127.0.0.1:$FrontendPort" -ForegroundColor DarkGray

$BackendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList "-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", "$BackendPort" `
    -WorkingDirectory $RepoRoot `
    -PassThru -NoNewWindow

$NpmCmd = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
if (-not $NpmCmd) { $NpmCmd = "npm.cmd" }

$FrontendProc = Start-Process -FilePath $NpmCmd `
    -ArgumentList "run", "dev", "--", "--port", "$FrontendPort", "--host", "127.0.0.1" `
    -WorkingDirectory $FrontendDir `
    -PassThru -NoNewWindow

try {
    $ready = $false
    for ($i = 0; $i -lt 25; $i++) {
        Start-Sleep -Milliseconds 400
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/health" -TimeoutSec 2
            if ($resp.ok) { $ready = $true; break }
        } catch {}
    }

    if ($ready) {
        Write-Host "`nAgent Tide ativo em http://127.0.0.1:$FrontendPort (Ctrl+C para encerrar)." -ForegroundColor Green
        if (-not $NoBrowser) {
            Start-Process "http://127.0.0.1:$FrontendPort"
        }
    } else {
        Write-Warning "Backend demorou para responder em http://127.0.0.1:$BackendPort/api/health."
    }

    while (-not $BackendProc.HasExited -and -not $FrontendProc.HasExited) {
        Start-Sleep -Milliseconds 500
    }
} finally {
    Write-Host "`nEncerrando Agent Tide..." -ForegroundColor Yellow
    if ($FrontendProc -and -not $FrontendProc.HasExited) {
        Stop-Process -Id $FrontendProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
