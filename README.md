# D.O.N.N.A.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Status](https://img.shields.io/badge/status-personal_use-blue.svg)]()
[![Python](https://img.shields.io/badge/python-3.12-blue.svg)]()
[![Stack](https://img.shields.io/badge/stack-local_only-green.svg)]()

> **D**iligent, **O**mniscient, **N**ative **N**otifying **A**ssistant
> *(Diligente, Onisciente, Notificadora Nativa e Assistente)*

Ferramenta pessoal pra lembrar compromissos com dias de antecedência via
**ligação telefônica** (Asterisk + softphone), com fallback Telegram. Inspirada
na Donna Paulsen de Suits: a secretária que sabe de tudo, antecipa o que você
vai precisar, e simplesmente liga quando é a hora.

> **Não é produto.** Single-user, single-tenant, "gambiarra elegante" pelo
> próprio dono. Veja `DESIGN.md` (configurado como project instructions no
> Cowork) pra contexto completo e as 24 decisões de design.

## Como funciona em uma frase

Você fala (texto ou áudio) com a Donna no Telegram → ela transcreve com Whisper,
interpreta com Llama 3.1 8B (Ollama local), confirma com você, sintetiza o
áudio do lembrete com Kokoro PT-BR (voz pf_dora) e agenda no APScheduler →
quando bate a hora da antecedência, ela manda o Asterisk te ligar via AMI →
você atende, ouve a Donna, fala sua resposta → ela transcreve, classifica
intenção e age (confirma direto, ou pede revisão no Telegram pra mudanças
destrutivas). Tudo local. Zero custo recorrente.

## Status atual

- [x] Design (DESIGN.md)
- [x] **Fase 0** — setup de ambiente (WSL2 + Docker + Asterisk + Splunk)
- [x] **Fase 1** — MVP caminho feliz **VALIDADO end-to-end**
- [ ] Fase 2 — Robustez (retry, fallback Telegram, confirmação inline de mudanças)
- [ ] Fase 3 — Confiabilidade (healthcheck diário 8h, backup SQLite, dashboards)
- [ ] systemd unit pra Donna rodar como serviço (não depender de terminal aberto)

## Quickstart

Você está começando do zero? Siga **[FASE0_GUIA.md](./FASE0_GUIA.md)**
passo a passo. Cada checkpoint precisa passar antes de avançar.

Já tem ambiente pronto? Veja `services/bot/README.md` (em breve) ou direto
o `services/bot/src/main.py`.

## Stack

| Componente | Tech | Onde roda |
|---|---|---|
| Cadastro / interação | Telegram bot (python-telegram-bot) | Bot nativo no WSL2 |
| Parser / intent | Llama 3.1 8B via Ollama HTTP | Container Docker |
| TTS (voz da Donna) | Kokoro PT-BR (`pf_dora`) | Container Docker (FastAPI) |
| STT (sua voz) | faster-whisper `small` | Container Docker (FastAPI) |
| Ligação | Asterisk PJSIP via AMI | Nativo no WSL2 |
| Telefone | MicroSIP no Windows | LAN/localhost via SIP |
| Agendamento | APScheduler + SQLAlchemyJobStore | Bot nativo no WSL2 |
| Storage | SQLite | Volume local |
| Logs | JSON estruturado → Splunk HEC + arquivo | Container Splunk |

## Estrutura

```
.
├── README.md
├── DESIGN.md              # fonte da verdade (project instructions no Cowork)
├── FASE0_GUIA.md          # como instalar e validar o ambiente
├── infra/
│   ├── docker-compose.yml # splunk, ollama, tts, stt
│   ├── .env.example
│   ├── splunk/
│   ├── wsl-scripts/
│   │   ├── port-forward.ps1
│   │   └── asterisk-setup.sh
│   └── asterisk-config/
│       ├── manager.conf.sample
│       ├── pjsip.conf.sample
│       └── extensions.conf.sample
├── services/
│   ├── bot/               # Donna (nativa no WSL2)
│   │   ├── requirements.txt
│   │   └── src/
│   │       ├── main.py            # orquestrador
│   │       ├── config.py          # .env loader
│   │       ├── db.py              # schema SQLite + CRUD
│   │       ├── models.py
│   │       ├── logger.py          # JSON estruturado → HEC + arquivo
│   │       ├── llm_client.py      # cliente Ollama
│   │       ├── parser.py          # cadastro: texto → struct
│   │       ├── intent.py          # resposta: classifica intenção
│   │       ├── scheduler.py       # APScheduler
│   │       ├── tts_client.py      # cliente serviço TTS
│   │       ├── stt_client.py      # cliente serviço STT
│   │       ├── telegram_handler.py
│   │       └── asterisk_bridge.py # AMI Originate + UserEvent + pipeline
│   ├── tts/               # Kokoro PT-BR (container)
│   └── stt/               # faster-whisper (container)
└── docs/
    └── DECISAO_25_LLM_VIA_CLI.md
```

## Princípios operacionais

- **Confiabilidade > features.** Falha silenciosa é o pior caso.
- **Observabilidade > suposição.** Splunk responde "esse lembrete disparou? quantas tentativas? o usuário atendeu? o que ele falou?" em uma query.
- **Reversibilidade.** Toda ação destrutiva (cancelar, reagendar) confirma no Telegram antes.
- **Local first.** Nada vai pra cloud externa. Ollama, Kokoro, Whisper, Asterisk: tudo no WSL2.

## Decisões revisadas pós-design

Mudanças aos 24 itens originais do DESIGN.md, em ordem de criação:

- **[Decisão 25 — LLM via Ollama local](./docs/DECISAO_25_LLM_VIA_CLI.md)** (2026-05-16, 3 revisões) — substitui SDK `anthropic` por Ollama local. Tentamos `claude --print` via subprocess mas não rota confiavelmente pela assinatura Max. Pivot final: Llama 3.1 8B em container Docker. Zero custo, zero dependência externa, zero leak.

## Próximos passos

1. ✅ Fase 0 (ambiente)
2. ✅ Fase 1 (MVP funcionando: cadastro, ligação, resposta classificada)
3. Criar systemd unit pra Donna rodar como serviço de boot.
4. Fase 2: retry 3x da ligação, fallback Telegram quando esgotar, confirmação inline de cancela/reagenda.
5. Fase 3: healthcheck diário 8h ("✅ sistema ok + próximos 48h"), backup SQLite gzipado, dashboards Splunk.
