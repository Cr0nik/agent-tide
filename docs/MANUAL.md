# Manual de Uso — Agent Tide

Guia prático para configurar, operar e extrair o máximo das suas **3 assinaturas consumer via OAuth** (**Gemini / Antigravity**, **Claude Code** e **ChatGPT / Codex**) sem gastar com API keys pagas.

---

## Sumário

1. [Instalação e Primeiros Passos](#1-instalação-e-primeiros-passos)
2. [Aba Chat & Barra Lateral](#2-aba-chat--barra-lateral)
3. [Cota Real das Assinaturas (Os 3 Planos)](#3-cota-real-das-assinaturas-os-3-planos)
4. [Aba Orquestrador](#4-aba-orquestrador)
5. [Aba Customizações (Skills · MCPs · Regras & Hooks)](#5-aba-customizações-skills--mcps--regras--hooks)
6. [Aba Configurações (Perfil · Voz J.A.R.V.I.S · Layout)](#6-aba-configurações-perfil--voz-jarvis--layout)
7. [Melhores Práticas no Dia a Dia](#7-melhores-práticas-no-dia-a-dia)
8. [Segurança, Privacidade e Troubleshooting](#8-segurança-privacidade-e-troubleshooting)

---

## 1. Instalação e Primeiros Passos

### Subindo o workspace localmente (Clone & Run autoconfigurável)

```powershell
# Windows (ou clique duplo em start.bat)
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

No 1º uso o `start.ps1`/`start.sh` executa automaticamente o setup completo: cria `.venv`, instala dependências, baixa automaticamente `@colbymchenry/codegraph`, `context-mode` e `rtk`, propaga todas as skills de economia (`.agents/skills/`) + `MASTER_RULES.md` + MCPs/hooks em todos os CLIs e inicializa o índice `.codegraph/`.

- **Interface Web:** `http://127.0.0.1:5173`
- **API Backend (FastAPI + SSE):** `http://127.0.0.1:8420`
- **Atalho 1-clique no Windows:** execute `start.bat`.

### Conectando suas assinaturas (100% OAuth — Zero API Key)

Você pode começar com **1, 2 ou 3 assinaturas ativas**. O Agent Tide remove automaticamente qualquer variável `*_API_KEY` antes de invocar cada CLI para garantir que nenhuma chamada caia em cobrança avulsa de API.

| Plano | CLI | Login OAuth | Fonte da Cota Real |
|---|---|---|---|
| **Gemini (Antigravity)** | `agy` (fallback `gemini`) | `gemini` → *Login with Google* (ou login no Antigravity) | `agy -p "/quota" --output-format json` (read-only) |
| **Claude Pro / Max / Team** | `claude` | `claude auth login` | `GET https://api.anthropic.com/api/oauth/usage` (OAuth read-only) |
| **ChatGPT Plus / Pro (Codex)** | `codex` | `codex login` (ou `codex login --device-auth`) | ChatGPT OAuth usage API + fallback `codex app-server` JSON-RPC |

> **Dica:** Após fazer login em qualquer terminal, clique no ícone de atualização (`↻`) no rodapé **Uso das Assinaturas** ou em **Revalidar & Propagar agora** dentro do painel do provedor.

---

## 2. Aba Chat & Barra Lateral

A tela principal reúne navegação global, projetos locais, conversas organizadas e o compositor multi-modelo com leitura de cota real em tempo real.

![Workspace de Chat e Barra Lateral do Agent Tide](./screenshots/01-chat-workspace.png)

### Barra Lateral (Esquerda)

1. **Navegação Global (topo):** alterna entre **Orquestrador**, **Customizações** (com contador `Skills · MCPs`) e **Configurações**.
2. **Projetos:**
   - Clique no ícone de pasta com `+` para adicionar qualquer repositório Git local (o modal também descobre repositórios locais automaticamente).
   - Clique em um projeto para **filtrar** apenas as conversas dele; passe o mouse sobre um projeto e clique em `+` para abrir uma conversa já vinculada a ele.
3. **Conversas:**
   - Clique em `...` ao passar o mouse em uma conversa para **Fixar no topo**, **Renomear**, **Escolher cor** (6 paletas visuais), **Subir/Descer** na ordem ou **Excluir**. Também suporta arrastar e soltar (*drag-and-drop*).
   - Conversas com o ícone de ondas estão com o modo **Orquestrador** habilitado.
4. **Uso das Assinaturas (`cota real`) no rodapé:**
   - Mostra em tempo real a **% livre** de cada um dos 3 planos, a barra proporcional com **marca branca do relógio do ciclo**, o resumo das janelas `5h` e `7d` e o countdown de reset (`↻`).
   - Clique em qualquer provedor para abrir o **Painel de Cota Real** detalhado; clique em `↻` no canto do bloco para forçar atualização imediata.

### Área de Chat e Compositor

- **Cabeçalho superior:** exibe título da conversa, branch Git ativa (em conversas de projeto), pílula clicável com provedor + **% livre real** e indicador de conexão SSE em tempo real.
- **Controles inline no compositor:**
  - **Provedor / Modelo / Esforço** permite alternar entre Gemini, Claude e ChatGPT e escolher o modelo e o esforço para a conversa. Ao trocar de provedor, o chat carrega a preferência daquela assinatura. [Modelo padrão por assinatura](#modelo-padrão-por-assinatura)
  - **Switch `Plan`:** ativa planejamento estruturado antes de editar código.
  - **Switch `Orquestrador`:** promove o fluxo da conversa para a esteira multi-agente completa (Critique Gate + Revisão Cruzada + Checkpoints Git + Failover 429).
  - **`OAuth Real` / `Simulação (Dry-Run)`:** alterne entre execução real usando sua assinatura ou simulação gratuita para testar a esteira sem consumir cota.
  - **Voz (Microfone e Modo Ligação):** clique no microfone para ditar ou no ícone de onda para iniciar o **Modo Ligação J.A.R.V.I.S** em tempo real.
  - **Rodapé do compositor:** selecione o projeto local e a **branch / worktree** (inclusive criando uma nova branch/worktree isolada sem sujar a `main`).
  - **Editor redimensionável:** arraste a borda superior do editor ou clique no ícone de expandir para escrever prompts longos com conforto.

### Respostas e métricas

- As respostas novas e antigas renderizam Markdown, incluindo títulos, negrito, listas, tabelas e blocos de código. Tabelas largas rolam dentro da mensagem.
- O orbe do J.A.R.V.I.S. se anima durante a espera e aparece estático ao lado da resposta pronta. Use **Ouvir** para reproduzir a resposta em voz alta.
- O rodapé mostra **Tempo**, medido do envio até a resposta ficar pronta, incluindo o upload de anexos. Mostra também o total de **tokens** informado pelo provedor. Quando o provedor não informa o total, o rodapé exibe **Tokens indisponíveis**. A simulação usa **0 tokens**. Mensagens gravadas antes da medição exibem apenas os dados disponíveis.
- Para consultar a cota da conta, abra **Uso das Assinaturas** na barra lateral. [Cota real das assinaturas](#3-cota-real-das-assinaturas-os-3-planos)

![Resposta do J.A.R.V.I.S. com orbe, tempo e tokens](./screenshots/07-chat-resposta.png)

---

## 3. Cota Real das Assinaturas (Os 3 Planos)

Clique em qualquer um dos 3 provedores no rodapé da barra lateral (ou na pílula do topo do chat) para inspecionar a cota real oficial da conta, sem estimativas locais.

![Painel de Cota Real da Assinatura](./screenshots/02-real-quota-drawer.png)

### Como ler cada indicador

| Elemento | O que significa |
|---|---|
| **Fonte (`agy /quota`, `Anthropic OAuth`, `ChatGPT OAuth`, `Codex RPC`)** | Confirma leitura direta e read-only da fonte oficial do provedor. Se aparecer `Cache (há Xm)`, o provedor falhou temporariamente ou deu 429 e o último snapshot válido está sendo exibido. |
| **Disponibilidade Efetiva (`X% livre`)** | Menor saldo entre as janelas que limitam o uso principal (ex.: `min(5h, Semanal)`). A janela mais restritiva recebe a etiqueta **`gargalo`**. |
| **Runway (`No ritmo até o reset` / `Esgota em ~Xm` / `Esgotada agora`)** | Projeção linear baseada no consumo atual desde o início do ciclo até o horário oficial de reset. |
| **Marca branca na barra (`\|`)** | Indica exatamente quanto tempo falta para a janela resetar. **Barra à direita da marca** = você tem folga (`+pp`); **barra à esquerda da marca** = ritmo acima da média linear (`-pp`, multiplicador `> 1.0x`). |
| **Outras Janelas & Limites por Modelo** | Mostra pools separados sem poluir o saldo principal — por exemplo, `Claude/GPT (AGY)` no Antigravity, limites específicos de modelo (`Fable`, `Opus`, `GPT-5.6`) ou `Uso extra` / créditos em Claude e Codex. |
| **Economia & Proteção (`6/6`)** | Verifica se os 6 pilares de economia de tokens estão ativos para aquele provedor (**Regras Unificadas**, **Skills de Economia Globais**, **Handoff MCP**, **Context Mode**, **CodeGraph** e **RTK**). |

### Ações no painel

- **Ícone `↻` no card de Cota Real:** consulta imediatamente a cota atual daquela assinatura.
- **Desbloquear Cooldown:** aparece quando a assinatura entrou em cooldown de 5h após um erro `429` e permite reativá-la manualmente assim que o limite resetar.
- **Revalidar & Propagar agora:** ressincroniza `MASTER_RULES.md`, MCPs e verifica novamente autenticação e cota.

---

## 4. Aba Orquestrador

Define **uma única vez** a estratégia global de failover e qualidade usada sempre que o switch **Orquestrador** estiver ligado em uma conversa.

![Aba de Configuração do Orquestrador](./screenshots/03-orchestrator.png)

### 1. Ordem de Failover das Assinaturas

- **Arraste os cards** (`01`, `02`, `03`) para escolher qual assinatura lidera a fila.
- Cada card exibe o **% livre real** (com barra colorida) e o placar de economia (`6/6`), facilitando colocar a assinatura com maior folga em 1º lugar.
- **Failover automático em 429:** se a assinatura ativa atingir limite, o Agent Tide salva o progresso atual via `git stash`, coloca a assinatura em cooldown de 5h e retoma no próximo provedor preservando contexto via **Handoff MCP (SQLite WAL)**.

### 2. Perfil de Modelos (Planejador → Executor)

| Perfil | Quando usar | Estratégia |
|---|---|---|
| **Máximo** | Arquitetura complexa, refatorações críticas e bugs difíceis | Modelos de fronteira com esforço `xhigh` no planejador e `high` no executor |
| **Padrão** | Desenvolvimento diário equilibrado | Planejador forte + executor intermediário para preservar cota semanal |
| **Eco** | Tarefas mecânicas, docs, scripts e sessões longas | Executor econômico (`3.8 Flash` / `Haiku` / `GPT-6 Luna`) que só escala após 2 falhas idênticas |

### 3. Comportamento Padrão

- **Revisão Cruzada Adversarial:** o 2º provedor da fila revisa criticamente o plano produzido pelo 1º antes da execução, apontando premissas não verificadas e furos de design.
- **Iniciar novas conversas em Modo Simulação (Dry-Run):** ideal para testar novas configurações de esteira, escalonamento e failover sem gastar cota real.
- **Diretório padrão do projeto:** caminho usado como default ao criar runs orquestradas.

---

## 5. Aba Customizações (Skills · MCPs · Regras & Hooks)

Centraliza tudo o que estende e padroniza o comportamento dos seus agentes em um único painel unificado.

![Aba Customizações com Skills e Visualizador SKILL.md](./screenshots/04-customizations.png)

### Sub-abas disponíveis

1. **Skills:** descobre dinamicamente todos os arquivos `SKILL.md` instalados (Antigravity Built-in, `~/.agents/skills`, Claude, Codex e skills do workspace). Use a busca para filtrar por nome/origem e clique em qualquer card para ler o conteúdo completo no **Visualizador SKILL.md** à direita.
2. **Servidores MCP:** lista todos os servidores MCP configurados (`handoff`, `codegraph`, `context-mode`, `context7`, etc.) e indica em quais provedores cada um está registrado.
3. **Regras & Hooks:** audita a sincronização do contrato unificado `config/MASTER_RULES.md` e hooks de compressão (como `RTK`) nos 3 CLIs.

### Botões no topo

- **Atualizar:** reescaneia o disco sem modificar arquivos.
- **Revalidar & Propagar Stack:** sincroniza regras unificadas e registra a stack de economia nos provedores configurados (preservando sempre suas regras pessoais fora dos blocos `<!-- AGENT-TIDE:START/END -->`).

---

## 6. Aba Configurações (Perfil · Voz J.A.R.V.I.S · Layout)

Personaliza sua experiência local. **Tudo nesta aba é salvo apenas no SQLite local (`data/agent_tide.db`, ignorado pelo Git)** — zero vazamento em commits.

![Aba Configurações com Perfil e Motor de Voz](./screenshots/05-settings.png)

### Seções

1. **Seu Perfil & Contexto para o Agent Tide:**
   - Informe seu nome (usado na saudação do J.A.R.V.I.S), papel/área e preferências globais (stack, idioma, estilo de resposta).
   - Injetado de forma compacta apenas no 1º turno de cada conversa para não desperdiçar tokens.
2. **Voz & J.A.R.V.I.S (Modo Ligação · Gemini 4 Neon High):**
   - **Zero CPU (Navegador):** usa reconhecimento nativo do Chrome/Edge com **0% de CPU local** (recomendado para uso diário).
   - **Sem GPU (CPU INT8):** Whisper base quantizado local na CPU (~0.4–0.8s em PT-BR), ideal para webviews ou uso offline de STT.
   - **GPU Local (CUDA):** Whisper small FP16 na VRAM de placas NVIDIA (~100ms), com fallback automático para CPU INT8 quando não há CUDA.
   - Permite escolher voz neural PT-BR, ajustar pronúncia falada (`Javis`), personalizar saudação, ligar/desligar efeito DSP cinematográfico e clicar em **Testar voz** antes de salvar.
3. **Chat & Editor de Prompts Longos:**
   - Escolha o modelo padrão de cada assinatura, a largura do chat e a altura padrão do editor.

### Modelo padrão por assinatura

1. Abra **Configurações → Chat & Editor de Prompts Longos**.
2. Em **Modelo padrão por assinatura**, escolha um modelo para **Gemini / Antigravity**, **Claude Code** ou **ChatGPT / Codex**. Cada seletor usa o catálogo daquele provedor. Escolha **Automático** para voltar à seleção do Agent Tide.
3. Clique em **Salvar alterações**. O padrão vale ao iniciar uma conversa, inclusive em um projeto, ou ao trocar de provedor no compositor. Ao reabrir uma conversa existente, o chat usa o modelo salvo nela.

Se um modelo sair do catálogo, o chat volta à seleção automática para aquele provedor. Os perfis da esteira continuam configurados na aba **Orquestrador**. [Perfis do Orquestrador](#2-perfil-de-modelos-planejador--executor)

![Seletores de modelo padrão para as três assinaturas](./screenshots/06-chat-modelos-padrao.png)

---

## 7. Melhores Práticas no Dia a Dia

### Fluxo recomendado por tipo de tarefa

- **Dúvidas rápidas, exploração ou ajustes pequenos:** use uma **Conversa Normal** ou de **Projeto** com `Orquestrador` desligado. O Agent Tide reutiliza a sessão do CLI entre turnos para aproveitar **cache de prompt** (~70–85% reaproveitado).
- **Features novas ou refatorações médias/grandes:**
  1. Vincule a conversa ao repositório e crie uma **branch ou worktree dedicada** no seletor inferior antes de começar.
  2. Ligue `Plan` (ou `Orquestrador`) para exigir o bloco `## Crítica & Premissas` antes de alterar código.
  3. Revise o plano e aprove a execução em checkpoints commitados no Git.

### Como preservar sua cota real nos 3 planos

1. **Olhe a marca branca da barra antes de rodar tarefas pesadas:** se a janela `5h` estiver à esquerda da marca com `runway` curto (`Esgota em ~Xm`), troque o provedor da conversa ou arraste outro plano para o topo em **Orquestrador**.
2. **Combine os perfis de esforço com o tamanho do problema:** reserve **Máximo (`xhigh`)** para design/debugging crítico; use **Padrão** ou **Eco** para tarefas repetitivas, testes simples e documentação.
3. **Mantenha `Economia & Proteção` em `6/6`:** Regras Unificadas + Skills Globais (`.agents/skills/`) + CodeGraph + Context Mode + RTK + Handoff MCP reduzem drasticamente o volume de tokens enviados em todas as sessões.
4. **Organize conversas paralelas por cor e pin:** fixe no topo as threads ativas da sprint e use cores por contexto (ex.: violeta para arquitetura, água-marinha para segurança/revisão, azul para exploração).
5. **Valide novos fluxos em `Dry-Run` primeiro:** ao alterar ordem de failover ou testar pipelines orquestrados, rode uma vez em **Simulação** (zero consumo de cota).

---

## 8. Segurança, Privacidade e Troubleshooting

### Garantias de segurança

- **Zero API Keys:** variáveis `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY` e quaisquer `*_API_KEY` são removidas de todos os subprocessos.
- **Leitura estritamente read-only de cota:** o Agent Tide **nunca** lê ou consome `refreshToken` (evitando derrubar sessões ativas do Claude Code / Codex).
- **Cache sem segredos:** `data/quota_cache.json` (ignorado pelo Git) armazena apenas janelas normalizadas e hash SHA-256 opaco de contexto — nunca tokens, cabeçalhos HTTP ou e-mails.
- **Preferências de modelos** ficam no SQLite local para o chat e podem ser ajustadas em **Configurações**. Para sobrescrever os perfis do Orquestrador na sua máquina, use `config/providers.local.yaml`, ignorado pelo Git.

### Problemas comuns e soluções rápidas

| Sintoma | Causa provável | Como resolver |
|---|---|---|
| Provedor mostra **`Fazer login`** | CLI sem sessão OAuth ativa | Rode `gemini`, `claude auth login` ou `codex login` no terminal e clique em `↻` em **Uso das Assinaturas** |
| Claude mostra **`Renovar OAuth`** | Access token expirou localmente, mas há sessão renovável | Execute `claude doctor` (ou abra o Claude Code) para o próprio CLI rotacionar o token, depois clique em `↻` |
| Provedor mostra badge **`cache`** | Rate limit temporário (`429`) ou erro de rede na API de cota | Aguarde o reset/retry-after e clique em `↻`; o último snapshot válido continua visível |
| Gemini mostra aviso de `gemini-api-key` | `~/.gemini/settings.json` fixado em API key | Execute `.\setup.ps1 -FixGeminiOAuth` ou clique em **Revalidar & Propagar agora** |
| Economia abaixo de `6/6` | Regras, skills ou MCP/binários ainda não propagados para algum CLI | Abra **Customizações** e clique em **Revalidar & Propagar Stack** (auto-instala binários ausentes e propaga tudo) |
| Modelo padrão marcado como **indisponível** | O catálogo do provedor mudou | Abra **Configurações** e selecione um modelo disponível ou **Automático** |
