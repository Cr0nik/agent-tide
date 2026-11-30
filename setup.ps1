<#
.SYNOPSIS
    Agent Tide — Bootstrap portátil para Windows (clone-ready, zero caminhos hardcoded).
.DESCRIPTION
    Cria .venv, instala dependências Python e Node, inicializa SQLite WAL, verifica/oferece
    instalar RTK, Context Mode e CodeGraph, sincroniza regras e registra MCPs/hooks nos CLIs detectados.
#>
param(
    [switch]$NonInteractive,
    [switch]$FixGeminiOAuth
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
Set-Location $RepoRoot

Write-Host "`n=== Agent Tide — Setup Portátil ===" -ForegroundColor Cyan
Write-Host "Diretório: $RepoRoot" -ForegroundColor DarkGray

# 1. Pré-requisitos
foreach ($tool in @("python", "node", "npm")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "Pré-requisito ausente no PATH: $tool. Instale antes de continuar."
    }
}

# 2. Ambiente virtual Python (.venv)
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "`n[1/5] Criando ambiente virtual .venv..." -ForegroundColor Cyan
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        uv venv .venv
    } else {
        python -m venv .venv
    }
} else {
    Write-Host "`n[1/5] Ambiente virtual .venv já existe." -ForegroundColor Green
}

Write-Host "[2/5] Instalando dependências Python (backend/requirements.txt)..." -ForegroundColor Cyan
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv pip install --python $VenvPython -r (Join-Path $RepoRoot "backend\requirements.txt")
} else {
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r (Join-Path $RepoRoot "backend\requirements.txt")
}

# 3. Dependências Frontend
Write-Host "`n[3/5] Instalando dependências Frontend (npm install)..." -ForegroundColor Cyan
Push-Location (Join-Path $RepoRoot "frontend")
try {
    npm install --no-audit --no-fund
} finally {
    Pop-Location
}

# 4. Inicializar SQLite WAL vazio
Write-Host "`n[4/5] Inicializando banco SQLite WAL (data/agent_tide.db)..." -ForegroundColor Cyan
& $VenvPython -c "from backend.db.store import StateStore; s = StateStore(); print('SQLite pronto | journal_mode =', s.get_journal_mode())"

# 5. Checar ferramentas opcionais de economia de tokens (RTK, CodeGraph, Context Mode)
Write-Host "`n[5/5] Verificando stack de economia de tokens..." -ForegroundColor Cyan
$OptionalNpm = @(
    @{ Name = "codegraph"; Pkg = "@codegraph/cli" },
    @{ Name = "context-mode"; Pkg = "context-mode" }
)
foreach ($item in $OptionalNpm) {
    if (Get-Command $item.Name -ErrorAction SilentlyContinue) {
        Write-Host "  [OK] $($item.Name) encontrado." -ForegroundColor Green
    } else {
        Write-Host "  [AUSENTE] $($item.Name) não encontrado no PATH." -ForegroundColor Yellow
        if (-not $NonInteractive) {
            $ans = Read-Host "  Deseja instalar '$($item.Pkg)' globalmente via npm? (s/N)"
            if ($ans -match "^[sSyY]") {
                npm install -g $item.Pkg
            }
        }
    }
}

if (Get-Command rtk -ErrorAction SilentlyContinue) {
    Write-Host "  [OK] rtk encontrado." -ForegroundColor Green
} else {
    Write-Host "  [AUSENTE] rtk não encontrado no PATH. Instale via https://github.com/rtk-ai/rtk (ou winget/cargo)." -ForegroundColor Yellow
}

# Propagar MASTER_RULES + MCPs + Hooks com backup prévio
Write-Host "`nSincronizando regras e registrando MCPs/hooks nos CLIs detectados..." -ForegroundColor Cyan
& $VenvPython (Join-Path $RepoRoot "backend\scripts\sync_rules.py") --workspace $RepoRoot

$StackArgs = @((Join-Path $RepoRoot "backend\scripts\register_stack.py"))
if ($FixGeminiOAuth) {
    $StackArgs += "--fix-gemini-oauth"
}
& $VenvPython @StackArgs

# Diagnóstico final
Write-Host "`n=== Diagnóstico Final de Provedores ===" -ForegroundColor Cyan
& $VenvPython -c "
from backend.orchestrator.engine import OrchestratorEngine
eng = OrchestratorEngine()
for p in eng.list_providers_status(refresh=True):
    eco = ', '.join(f'{k}={v}' for k, v in p['economy'].items())
    print(f\"- {p['display_name']:8s} | status={p['status']:13s} | {eco}\")
"

Write-Host "`nSetup concluído! Execute .\start.ps1 (ou clique em start.bat) para abrir o Agent Tide." -ForegroundColor Green
