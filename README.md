# Agent Tide

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Workspace e orquestrador local multi-agentes (**Gemini / Antigravity**, **Claude Code**, **ChatGPT / Codex**) operando **exclusivamente com assinaturas consumer (OAuth via CLIs oficiais)** — com bloqueio estrito de variáveis `*_API_KEY`, **leitura de cota real (5h/7d, ritmo e runway) nos 3 planos**, economia de tokens unificada (`6/6`, com skills canônicas versionadas no Git e auto-instalação de CodeGraph/Context Mode/RTK), Critique Gate anti-alucinação, Handoff MCP via SQLite WAL, failover com `git stash` + cooldown de 5h, **Conversas Normais**, **Projetos por Branch/Worktree**, **Voz J.A.R.V.I.S** e **Central de Customizações**.

> **Novo por aqui?** Leia o **[Manual Completo com Prints (`docs/MANUAL.md`)](docs/MANUAL.md)** explicando cada aba, como ler a cota real dos 3 planos e as melhores práticas de uso.

![Interface Principal do Agent Tide com Cota Real das 3 Assinaturas](docs/screenshots/01-chat-workspace.png)

---

## Rodar em outro computador (Clone & Run — Autoconfigurável)

Basta clonar e iniciar — no 1º uso o Agent Tide cria `.venv`, instala dependências, baixa automaticamente **`@colbymchenry/codegraph`**, **`context-mode`** e **`rtk`**, propaga todas as **skills de economia (`.agents/skills/`)** e `MASTER_RULES.md` para todas as sessões (Antigravity, Gemini CLI, Claude Code e Codex), registra MCPs/hooks e inicializa `.codegraph/`:

```powershell
# Windows (PowerShell ou 1 clique em start.bat)
git clone https://github.com/Cr0nik/agent-tide.git
cd agent-tide
.\start.ps1
```

```bash
# macOS / Linux
git clone https://github.com/Cr0nik/agent-tide.git
cd agent-tide
./start.sh
```

As regras globais ativam a economia desde o primeiro turno nos clientes locais configurados. Ponytail orienta a menor mudança completa em tarefas de código. Headroom compacta resultados extensos e inclui os utilitários Python para recuperar os originais. Versões incorporadas: [Ponytail](https://github.com/DietrichGebert/ponytail/tree/ebd8654c2c627f721eb8f9c0d1bd4090a29f9e10) e [Headroom Skill](https://github.com/roman-ryzenadvanced/headroom-skill/tree/118466d7737ebc42806c331e44bd251b5222d59b).

- **Backend FastAPI + SSE:** `http://127.0.0.1:8420` (revalida e ressincroniza skills/regras/MCPs automaticamente ao iniciar)
- **Interface "Calma e Ondas":** `http://127.0.0.1:5173`
- **Setup explícito sem abrir servidor:** `.\setup.ps1` (Windows) ou `./setup.sh` (macOS/Linux).

---

## Cota Real das 3 Assinaturas (Sem Estimativa Local)

Acompanha em tempo real o saldo oficial (read-only, sem tocar em `refreshToken` e sem usar API keys) com disponibilidade efetiva (`% livre`), janela gargalo, marcador de relógio do ciclo e projeção de esgotamento (`runway`):

- **Gemini / Antigravity:** consulta `agy -p "/quota" --output-format json` (janelas `5h` e `Semanal` separadas do pool `Claude/GPT`).
- **Claude Code:** consulta `https://api.anthropic.com/api/oauth/usage` via sessão OAuth local (`~/.claude/.credentials.json` ou `CLAUDE_CODE_OAUTH_TOKEN`), suportando `limits[]` por modelo e `extra_usage`.
- **ChatGPT / Codex:** consulta os endpoints OAuth do ChatGPT (`~/.codex/auth.json`) com fallback JSON-RPC via `codex app-server`, suportando limites por modelo, créditos e detecção de `bound_conflict`.

Veja detalhes e prints no [Manual Completo — Cota Real das Assinaturas](docs/MANUAL.md#3-cota-real-das-assinaturas-os-3-planos).

---

## Modelos do chat e perfis do Orquestrador

Em **Configurações → Chat & Editor de Prompts Longos → Modelo padrão por assinatura**, escolha um modelo para Gemini / Antigravity, Claude Code e ChatGPT / Codex. O chat usa a preferência ao iniciar uma conversa ou ao trocar de provedor. A opção **Automático** usa a seleção do Agent Tide. [Veja como configurar os modelos do chat](docs/MANUAL.md#modelo-padrão-por-assinatura).

Na aba **Orquestrador**, escolha um dos perfis `Eco`, `Padrão` ou `Máximo`. Para sobrescrever os perfis localmente, use `config/providers.local.yaml`, ignorado pelo Git.

| Provedor | CLI | Modo **Máximo (Power)** | Modo **Padrão** | Modo **Eco** |
|---|---|---|---|---|
| **Gemini / Antigravity** | `agy` (fallback `gemini`) | Plan: `gemini-4-neon-xhigh` (`xhigh`) · Exec: `gemini-4-hydrogen-high` (`high`) | Plan: `gemini-4-neon-xhigh` (`xhigh`) · Exec: `gemini-4-hydrogen-high` (`high`) | Plan: `gemini-4-neon-high` (`high`) · Exec: `gemini-3.8-flash-medium` (`medium`) |
| **Claude Code** | `claude` (`--model`, `--effort`) | Plan: `fable` (`xhigh`) · Exec: `opus` (`high`) | Plan: `opus` (`high`) · Exec: `sonnet` (`high`) | Plan: `sonnet` (`high`) · Exec: `haiku` (`low`) |
| **ChatGPT / Codex** | `codex` (`-m`, `model_reasoning_effort`) | Plan: `gpt-5.6-terra` (`xhigh`) · Exec: `gpt-reserve` (`high`) | Plan: `gpt-5.6-terra` (`xhigh`) · Exec: `gpt-reserve` (`medium`) | Plan: `gpt-reserve` (`high`) · Exec: `gpt-6-luna` (`low`) |

---

## Conectar as 3 Assinaturas (OAuth — Zero API Key)

O Agent Tide **nunca** solicita ou usa API keys pagas e remove qualquer `*_API_KEY` do ambiente de cada subprocesso. Você pode usar com apenas 1 assinatura ativa ou testar tudo no **Modo Simulação (Dry-Run)**; quando ativar novas assinaturas, faça login no terminal e clique em **Revalidar & Propagar agora** no painel do provedor.

| Provedor | Instalação (se ausente) | Login OAuth da Assinatura |
|---|---|---|
| **Gemini / Antigravity** | `npm install -g @google/gemini-cli` (ou Antigravity CLI `agy`) | `gemini` → *Login with Google* (`oauth-personal`, ou `.\setup.ps1 -FixGeminiOAuth`) |
| **Claude** | `npm install -g @anthropic-ai/claude-code` | `claude auth login` |
| **ChatGPT (Codex)** | `npm install -g @openai/codex` | `codex login` (ou `codex login --device-auth`) |

---

## Guia das Abas (Resumo)

- **Chat & Barra Lateral** reúne conversas livres e por projeto, seleção de provedor, voz J.A.R.V.I.S. e respostas em Markdown. O rodapé da resposta mostra o tempo desde o envio e os tokens reportados pelo provedor. [Controles do chat](docs/MANUAL.md#2-aba-chat--barra-lateral)
- **[Orquestrador](docs/MANUAL.md#4-aba-orquestrador):** ordem de failover arrastável com `% livre` real, perfis `Máximo | Padrão | Eco`, Revisão Cruzada Adversarial e Dry-Run.
- **[Customizações](docs/MANUAL.md#5-aba-customizações-skills--mcps--regras--hooks):** descoberta unificada de **Skills** (`SKILL.md`), **Servidores MCP** e **Regras & Hooks** com propagação 1-clique.
- **Configurações** reúne o perfil pessoal, o motor de voz, o layout do editor e o modelo padrão de chat por assinatura. As preferências ficam no SQLite local. [Opções de configuração](docs/MANUAL.md#6-aba-configurações-perfil--voz-jarvis--layout)

---

## Testes Automatizados

```powershell
.\.venv\Scripts\pytest.exe backend/tests -v
```

---

## Licença

Distribuído sob a licença **MIT**. Consulte o arquivo [LICENSE](LICENSE) para mais detalhes.

Copyright © 2026 [Cr0nik](https://github.com/Cr0nik).
