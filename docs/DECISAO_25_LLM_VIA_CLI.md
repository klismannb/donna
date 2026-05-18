# Decisão 25 — LLM via Ollama local

**Data:** 2026-05-16 (3 revisoes ate fechar)
**Status:** aceita (revisao final)
**Substitui:** parte da tabela tecnica da seção 4 do DESIGN.md
  ("Parser / intent | Claude API (SDK `anthropic`) | API key do usuario")

## Contexto

Design original usava SDK `anthropic` em Python chamando a Anthropic API com
credito pago em console.anthropic.com.

Usuario quer **zero custo adicional** alem da assinatura ja existente
(Claude Code Max).

## Tentativas que NAO funcionaram (registro pra futuras decisoes)

### Tentativa 1 — `anthropic` SDK + API key
Rejeitada upfront. Exige saldo API pago, oposto do objetivo.

### Tentativa 2 — `claude --print` subprocess sem PTY
Testado: `subprocess.run(["claude", "--print", "..."])`.
Falhou com: `Credit balance is too low`.
Causa: `claude --print` em modo nao-interativo rota via Anthropic API, NAO
via OAuth/subscription do Claude Code.

### Tentativa 3 — `claude --print` subprocess com PTY (via `script`)
Testado: `script -qc "claude --print '...'" /dev/null` envolvendo o subprocess.
Resultado: **inconsistente**. No terminal interativo funciona (returna a
resposta usando subscription). Via subprocess Python, mesmo com PTY criado
(escapes ANSI no output confirmam PTY), falha com `Credit balance is too low`.

Hipotese: Claude Code tem heuristica de roteamento mais complexa que so
TTY/no-TTY. Talvez verifica stdin TTY, stderr TTY, env vars como `TERM`,
ou simplesmente decidiu rotear `--print` sempre via API em alguma versao.

Confirmado em 2026-05-16 com Claude Code v2.1.121 e saldo API $0.00.

**Conclusao**: `claude --print` nao eh confiavel pra uso programatico
sem creditos API. Mesmo se funcionasse hoje, depende de comportamento
nao-documentado que pode quebrar a qualquer release.

## Decisao final: Ollama local

Bot chama um modelo de linguagem **local** via Ollama (HTTP API).

- **Container**: `ollama/ollama:latest`, gerenciado pelo docker-compose
- **Modelo recomendado**: `llama3.1:8b` (4.7GB, qualidade boa em PT-BR)
- **Alternativas**: `qwen2.5:7b`, `gemma2:9b`, `mistral-nemo:12b`
- **Endpoint**: `POST http://ollama:11434/api/generate`
- **Custo**: 0 (sempre)
- **Latencia**: ~5-15s em CPU pra prompts de ~500 tokens (modelo 8B).
  Com GPU NVIDIA + CUDA, cai pra 1-3s.
- **Privacidade**: tudo local. Nenhum prompt sai do WSL2.

## Impactos no design

### Tabela tecnica (secao 4 do DESIGN)

Linha "Parser / intent" muda:

| Componente | Era | Vira |
|---|---|---|
| Parser / intent | Claude API (SDK `anthropic`) | Ollama (HTTP local) |
| | API key obrigatoria | Sem credenciais |

### Topologia (seção 2 do DESIGN)

Bot volta a poder rodar em Docker OU nativo no WSL2 — escolha sua. Recomendo
manter nativo (Decisao 25 inicial) pra acesso direto a /var/lib/asterisk/.

Stack final em Docker:

```
Docker Compose:
  - splunk    (logs)
  - ollama    (LLM local)         ← NOVO
  - tts       (FastAPI + Kokoro)
  - stt       (FastAPI + faster-whisper)

Nativos no WSL2:
  - Asterisk  (Decisao 19)
  - Bot       (subprocesso Python systemd, chama Ollama via HTTP localhost:11434)
```

### Variaveis de ambiente

Novas:
- `OLLAMA_URL` — default `http://localhost:11434` (se bot e Ollama na mesma
  maquina) ou `http://ollama:11434` (se ambos em Docker compose).
- `OLLAMA_MODEL` — default `llama3.1:8b`.

Aposentadas:
- `ANTHROPIC_API_KEY` — fica no `.env.example` como legado documentado, vazio.

### Implementacao no bot

```python
# services/bot/src/llm_client.py
import json
import urllib.request

def call_llm(prompt: str, timeout: int = 120) -> str:
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.1},
    }
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())["response"].strip()
```

`parser.py` e `intent.py` chamam `call_llm_json(prompt)`.

## Riscos novos (atualizam a secao 11 do DESIGN)

10. **Qualidade de parse de PT-BR pior que Claude/GPT** — modelos 7B-8B
    locais podem errar mais em datas relativas ("daqui a 3 dias uteis",
    "depois de amanha"). Mitigacao: a Decisao 8 ja exige confirmacao
    visual antes de salvar. Erros sao detectados pelo usuario.

11. **Latencia maior** — 5-15s em CPU vs ~500ms da API Anthropic. Aceitavel
    pra cadastro/resposta (nao roda no callback de ligacao).

12. **Memoria + storage** — Ollama com modelo 8B usa ~6GB RAM ativo e ~5GB
    de disco. Em maquina com 16GB+ total, sem problema.

13. **Sem GPU = lento** — se a maquina nao tem NVIDIA + CUDA, Ollama usa
    CPU e demora. Aceitavel pro caso de uso (uso esporadico).

## O que NAO muda

- Decisoes 1-16 e 18-24 do DESIGN permanecem validas.
- Prompts (secao 8) idem — modelos 8B+ entendem instrucoes JSON estruturadas
  com prompts bem-feitos.
- Schema SQLite, scheduler, fluxo de Telegram/ligacao — nada muda.

## Setup pratico

```bash
# 1. Subir Ollama
cd infra
docker compose up -d ollama

# 2. Baixar modelo (uma vez)
docker exec lembrete-ollama ollama pull llama3.1:8b

# 3. Testar
docker exec lembrete-ollama ollama list
docker exec lembrete-ollama ollama run llama3.1:8b "Diga ola em portugues"

# 4. Testar via Python client
export PYTHONPATH="$PWD/../services/bot/src"
python3 ../services/bot/src/llm_client.py
```

## Tentativa 4 (futura) — escapar do Ollama se qualidade for ruim

Se na pratica a Llama 3.1 8B errar muito em datas em PT-BR, ordem de
fallback:
1. Trocar pra `qwen2.5:7b` (melhor em ja na pratica em alguns benchmarks)
2. Trocar pra `mistral-nemo:12b` (mais pesado, melhor qualidade)
3. Trocar pra `gemma2:9b` (Google)
4. Em ultimo caso, pagar API Anthropic ($5 dura ~1 ano)
