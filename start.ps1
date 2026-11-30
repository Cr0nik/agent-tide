<#
.SYNOPSIS
    Agent Tide — Autoconfigura no 1º uso, escolhe portas livres automaticamente e inicia backend FastAPI + frontend Vite.
#>
param(
    [int]$BackendPort = 8420,
    [int]$FrontendPort = 5173,
    [switch]$NoBrowser,
    [switch]$SkipAutoSetup,
    [switch]$NoReload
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

function Test-TcpPortFree {
    param([int]$Port)
    try {
        $active = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
        foreach ($ep in $active) {
            if ($ep.Port -eq $Port) {
                return $false
            }
        }
    } catch {}
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
        $listener.Start()
        return $true
    } catch {
        return $false
    } finally {
        if ($listener) { try { $listener.Stop() } catch {} }
    }
}

function Find-FreeTcpPort {
    param(
        [int]$PreferredPort,
        [int[]]$ExcludePorts = @()
    )
    for ($p = $PreferredPort; $p -lt ($PreferredPort + 100); $p++) {
        if ($ExcludePorts -contains $p) { continue }
        if (Test-TcpPortFree -Port $p) {
            return $p
        }
    }
    # Fallback to an OS-assigned ephemeral port
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $ephemeral = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    $listener.Stop()
    return $ephemeral
}

function Stop-ProcessTree {
    param([int]$ProcessId)
    if ($ProcessId -le 0) { return }
    try {
        & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
    } catch {
        Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    }
}

$RequestedBackend = $BackendPort
$RequestedFrontend = $FrontendPort
$BackendPort = Find-FreeTcpPort -PreferredPort $BackendPort
$FrontendPort = Find-FreeTcpPort -PreferredPort $FrontendPort -ExcludePorts @($BackendPort)

if ($BackendPort -ne $RequestedBackend) {
    Write-Host "Porta $RequestedBackend ocupada — backend ajustado automaticamente para $BackendPort." -ForegroundColor Yellow
}
if ($FrontendPort -ne $RequestedFrontend) {
    Write-Host "Porta $RequestedFrontend ocupada — frontend ajustado automaticamente para $FrontendPort." -ForegroundColor Yellow
}

$env:AGENT_TIDE_BACKEND_PORT = "$BackendPort"
$env:AGENT_TIDE_BACKEND_URL = "http://127.0.0.1:$BackendPort"
$env:AGENT_TIDE_FRONTEND_PORT = "$FrontendPort"

Write-Host "Iniciando Agent Tide..." -ForegroundColor Cyan
Write-Host "  Backend : http://127.0.0.1:$BackendPort" -ForegroundColor DarkGray
Write-Host "  Frontend: http://127.0.0.1:$FrontendPort" -ForegroundColor DarkGray

$UvicornArgs = @("-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", "$BackendPort")
if (-not $NoReload) {
    $UvicornArgs += @("--reload", "--reload-dir", "backend")
}

$BackendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList $UvicornArgs `
    -WorkingDirectory $RepoRoot `
    -PassThru -NoNewWindow

$NpmCmd = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
if (-not $NpmCmd) { $NpmCmd = "npm.cmd" }

$FrontendProc = Start-Process -FilePath $NpmCmd `
    -ArgumentList "run", "dev", "--", "--port", "$FrontendPort", "--host", "127.0.0.1", "--strictPort" `
    -WorkingDirectory $FrontendDir `
    -PassThru -NoNewWindow

try {
    $ready = $false
    for ($i = 0; $i -lt 35; $i++) {
        if ($BackendProc.HasExited) { break }
        Start-Sleep -Milliseconds 400
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/api/health" -TimeoutSec 2
            if ($resp.ok -and (-not $resp.service -or $resp.service -eq "agent-tide")) {
                $ready = $true
                break
            }
        } catch {}
    }

    if ($ready) {
        Write-Host "`nAgent Tide ativo em http://127.0.0.1:$FrontendPort (Ctrl+C para encerrar)." -ForegroundColor Green
        if (-not $NoBrowser) {
            Start-Process "http://127.0.0.1:$FrontendPort"
        }
    } elseif ($BackendProc.HasExited) {
        Write-Warning "Backend encerrou inesperadamente (código $($BackendProc.ExitCode))."
    } else {
        Write-Warning "Backend demorou para responder em http://127.0.0.1:$BackendPort/api/health."
    }

    while (-not $BackendProc.HasExited -and -not $FrontendProc.HasExited) {
        Start-Sleep -Milliseconds 500
    }
} finally {
    Write-Host "`nEncerrando Agent Tide..." -ForegroundColor Yellow
    if ($FrontendProc -and -not $FrontendProc.HasExited) {
        Stop-ProcessTree -ProcessId $FrontendProc.Id
    }
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Stop-ProcessTree -ProcessId $BackendProc.Id
    }
}
