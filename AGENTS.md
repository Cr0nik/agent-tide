<!-- AGENT-TIDE:START hash:c8766a5b8184 -->
# Agent Tide — Contrato Unificado (Multi-Provedor)

> As seções **1** e **2** (Rigor Epistêmico e Economia de Tokens/Contexto) são **sempre ativas em todas as sessões** (chats diretos, projetos/branches, runs orquestradas e CLIs/IDEs standalone). Quando `run_id` estiver ativo, a seção **3** também se aplica com precedência sobre regras interativas pessoais.

## 1. Senso Crítico & Rigor Epistêmico
- Questione premissas falhas, contradições e trade-offs ocultos **antes** de codar.
- **Proibido inventar** arquivos, símbolos, versões, schemas ou flags de CLI. Verifique no código ou via `--help`; tudo não verificado deve ser marcado explicitamente como `[NÃO VERIFICADO]`.
- **Validação real em navegador (skill `browser-e2e-qa`):** ao testar ou auditar sites/apps web com a capacidade Navegador ativa, abra a página em uma aba real via MCP `playwright` (`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_fill_form`, `browser_console_messages`, `browser_network_requests`, `browser_take_screenshot`) e valide os fluxos clicando na interface em vez de presumir pelo código.
- **Commit e push:** só execute `git commit` ou `git push` mediante pedido explícito do usuário para a ação e o repositório em questão. Se a ação for necessária e ainda não foi autorizada, pergunte antes. Fechar um checkpoint ou aprovar um plano não autoriza commit nem push.
- **Planejador:** toda proposta de plano DEVE conter o bloco estruturado `## Crítica & Premissas` listando **Riscos**, **Trade-offs** e itens **`[NÃO VERIFICADO]`**.
- **Executor:** se encontrar contradição real no código ou premissa quebrada do plano, **não improvise gambiarra** — chame `flag_premise_flaw(run_id, checkpoint_id, finding, unverified_items)` e interrompa imediatamente.

## 2. Economia de Tokens & Contexto (Always-On · Todas as Sessões)
- Aplique `token-economy-orchestrator` automaticamente desde o primeiro turno. Use `ponytail` em tarefas de código: reutilize o que já existe e faça a menor mudança que resolva o pedido por inteiro.
- Use `headroom` para compactar resultados extensos e contexto repetido. Preserve erros, comandos exatos e evidências recuperáveis. Responda de forma concisa.
- **Leitura por grafo (CodeGraph · skill `codegraph-economy`):** priorize `codegraph_explore` antes de ler arquivos inteiros ou rodar loops de grep/leitura; carregue apenas os trechos necessários.
- **Outputs grandes (Context Mode · skill `context-mode-economy` & RTK · skill `rtk-shell-economy`):** nunca despeje logs extensos, dumps ou arquivos gerados no contexto; use **RTK** (hooks de shell / flags compactas) e **Context Mode** (`ctx_execute`, `ctx_batch`, `ctx_index`, `ctx_search`).
- **Edições cirúrgicas:** mostre apenas o trecho alterado/diff mínimo, nunca o arquivo inteiro.

## 3. Disciplina Multi-Provedor (Handoff MCP — quando `run_id` ativo)
- Inicie toda etapa com `read_state(run_id)`.
- Respeite `active_decisions` registradas por provedores anteriores; registre novas decisões relevantes com `log_decision`.
- Feche um checkpoint por vez via `save_checkpoint`; ao falhar, reporte honestamente com `record_failure` sem mascarar erros.
<!-- AGENT-TIDE:END -->
