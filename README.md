# Agent Tide

Orquestrador local multi-agentes (**Gemini**, **Claude**, **ChatGPT/Codex**) projetado para operar **exclusivamente com assinaturas consumer (OAuth via CLIs oficiais)** — com bloqueio estrito de variáveis `*_API_KEY`, economia de tokens unificada nos 3 agentes, Critique Gate anti-alucinação, Handoff MCP via SQLite WAL e failover com `git stash` + cooldown de 5h.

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

## Conectar as 3 Assinaturas (OAuth — Zero API Key)

O Agent Tide **nunca** solicita ou usa API keys pagas e remove qualquer `*_API_KEY` do ambiente de cada subprocesso. Você pode usar com apenas 1 assinatura ativa ou testar tudo no **Modo Simulação (Dry-Run)**; quando ativar novas assinaturas, faça login no terminal e clique em **Revalidar & Propagar agora** no painel do provedor.

| Provedor | Instalação (se ausente) | Login OAuth da Assinatura |
|---|---|---|
| **Gemini** | `npm install -g @google/gemini-cli` | `gemini` → selecione *Login with Google* (garanta `oauth-personal` em `~/.gemini/settings.json` ou use `.\setup.ps1 -FixGeminiOAuth`) |
| **Claude** | `npm install -g @anthropic-ai/claude-code` | `claude auth login` |
| **ChatGPT (Codex)** | `npm install -g @openai/codex` | `codex login` (ou `codex login --device-auth`) |

---

## Arquitetura & Protocolos

- **SQLite WAL (`data/agent_tide.db`):** tabelas `runs`, `checkpoints`, `decisions`, `critiques`, `provider_cooldowns` e `events` (ignoradas no Git).
- **Servidor Handoff MCP (`backend/mcp_handoff/server.py`):** expõe `read_state`, `save_checkpoint`, `log_decision`, `record_failure` e `flag_premise_flaw`.
- **Critique Gate estrutural (`backend/orchestrator/critique_gate.py`):** bloqueia aprovação de planos sem `## Crítica & Premissas` (Riscos, Trade-offs e itens `[NÃO VERIFICADO]`).
- **Revisão Cruzada Adversarial:** aciona o próximo provedor da esteira para contestar premissas e checar itens `[NÃO VERIFICADO]`.
- **Escalonamento & Failover:** 2 falhas idênticas em faixa Eco escalam automaticamente para o modelo topo (`escalation`); erro 429/cota dispara `git stash`, cooldown de 5h e failover preservando decisões e itens `[NÃO VERIFICADO]` no SQLite.
- **Economia Unificada:** `sync_rules.py` sincroniza `config/MASTER_RULES.md` por hash (sem `mklink`) e `register_stack.py` propaga `handoff`, `codegraph`, `context-mode` e hooks `rtk` com backup automático.
- **Customização local sem sujar o Git:** crie `config/providers.local.yaml` (ignorado pelo `.gitignore`) para sobrescrever nomes de modelos por faixa.

---

## Testes Automatizados

```powershell
.\.venv\Scripts\pytest.exe backend/tests -v
```
