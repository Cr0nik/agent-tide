<#
.SYNOPSIS
    Agent Tide — Bootstrap 100% autoconfigurável para Windows (clone-ready, zero download manual).
.DESCRIPTION
    Cria .venv, instala dependências Python e Node, inicializa SQLite WAL, auto-instala
    @colbymchenry/codegraph, context-mode e rtk (via winget ou GitHub Release), propaga
    MASTER_RULES.md + todas as skills de economia (.agents/skills/) + MCPs/hooks em todos os CLIs
    e inicializa o índice .codegraph automaticamente.
#>
param(
    [switch]$NonInteractive,
    [switch]$FixGeminiOAuth,
    [switch]$SkipToolInstall
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot
Set-Location $RepoRoot

Write-Host "`n=== Agent Tide — Setup Portátil Autoconfigurável ===" -ForegroundColor Cyan
Write-Host "Diretório: $RepoRoot" -ForegroundColor DarkGray

# 1. Pré-requisitos base
foreach ($tool in @("python", "node", "npm")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "Pré-requisito ausente no PATH: $tool. Instale Python 3.11+ e Node.js 20+ antes de continuar."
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

# 5. Auto-instalar e propagar stack completa de economia e Browser QA
#    (@colbymchenry/codegraph, context-mode, @playwright/mcp, rtk, MASTER_RULES, .agents/skills, MCPs, hooks, .codegraph)
Write-Host "`n[5/5] Autoconfigurando stack (CodeGraph, Context Mode, Playwright MCP, RTK, Skills, Regras e MCPs)..." -ForegroundColor Cyan
$BootArgs = @(
    (Join-Path $RepoRoot "backend\scripts\bootstrap_economy.py"),
    "--workspace",
    $RepoRoot
)
if ($FixGeminiOAuth) {
    $BootArgs += "--fix-gemini-oauth"
}
if ($SkipToolInstall) {
    $BootArgs += "--no-install"
}
& $VenvPython @BootArgs

# Diagnóstico final
Write-Host "`n=== Diagnóstico Final de Provedores ===" -ForegroundColor Cyan
& $VenvPython -c "
from backend.orchestrator.engine import OrchestratorEngine
eng = OrchestratorEngine()
for p in eng.list_providers_status(refresh=True, include_quota=False):
    eco = ', '.join(f'{k}={v}' for k, v in p['economy'].items())
    active = sum(1 for v in p['economy'].values() if v == 'active')
    total = len(p['economy'])
    print(f\"- {p['display_name']:8s} | status={p['status']:13s} | eco={active}/{total} ({eco})\")
"

Write-Host "`nSetup concluído! Execute .\start.ps1 (ou clique em start.bat) para abrir o Agent Tide." -ForegroundColor Green
