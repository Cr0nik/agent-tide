# Agent Tide

Workspace e orquestrador local multi-agentes (**Gemini / Antigravity**, **Claude Code**, **ChatGPT / Codex**) operando **exclusivamente com assinaturas consumer (OAuth via CLIs oficiais)** — com bloqueio estrito de variáveis `*_API_KEY`, economia de tokens unificada nos 3 agentes, Critique Gate anti-alucinação, Handoff MCP via SQLite WAL, failover com `git stash` + cooldown de 5h, **Conversas Normais**, **Projetos por Branch** e **Central de Customizações (Skills · MCPs · Regras & Hooks)**.

---

## Rodar em outro computador (3 passos)

```powershell
git clone https://github.com/Cr0nik/agent-tide.git
cd agent-tide
.\setup.ps1
.\start.ps1
```

- **Backend FastAPI + SSE:** `http://127.0.0.1:8420`
- **Interface "Calma e Ondas":** `http://127.0.0.1:5173`
- Alternativa de 1 clique no Windows: execute `start.bat`.

---

## Perfis de Modelos & Esforço (Verificados localmente)

Todos os perfis abaixo podem ser alternados na interface (`Eco | Padrão | Máximo`) ou sobrescritos em `config/providers.local.yaml` (ignorado pelo Git):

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

## Funcionalidades do Workspace

- **Orquestrador Multi-Agentes:** Esteira arrastável com failover 429 + `git stash` + cooldown 5h, Critique Gate (`## Crítica & Premissas`), Revisão Cruzada Adversarial, Escalonamento automático após 2 falhas idênticas e pausa humana via `flag_premise_flaw`.
- **Conversas Normais & Projetos por Branch:** Sidebar estilo Gemini/Antigravity com conversas livres, chats vinculados a repositório + branch Git (com seletor e criador de branch seguro), seletor inline de provedor/modelo/esforço e promoção 1-clique para Run Orquestrada.
- **Central de Customizações:** Descoberta dinâmica de **Skills** (`SKILL.md` de Antigravity, `~/.agents/skills`, Claude, Codex e workspace), **Servidores MCP** unificados e **Regras & Hooks** (`MASTER_RULES.md`, `RTK`, `CodeGraph`, `Context Mode`).

---

## Testes Automatizados

```powershell
.\.venv\Scripts\pytest.exe backend/tests -v
```
