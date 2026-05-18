# Security Policy

## Audit history

Audit interno realizado em 2026-05-18 (referência: framework NIST CSF + CIS Linux
+ OWASP Top 10). Findings classificados Critical/High/Medium/Low. Fixes
aplicados em `chore(security): apply audit quick wins`:

- **H-02**: AMI bind alterado pra `127.0.0.1` em `manager.conf.sample`
- **L-04**: prompts do parser/intent agora delimitam input do usuário com
  `<<<USER>>>...<<<END_USER>>>` (mitigação de prompt injection)
- **L-05**: heartbeat task agora cancela limpa no shutdown
- **M-02**: `infra/scripts/backup-db.sh` (gpg AES256 + gzip)
- **M-05**: PII masking opcional (`LEMBRETE_MASK_PII=true`)
- **Pre-commit hook**: `.githooks/pre-commit` bloqueia commit com padrão
  de segredo. Instala uma vez: `git config core.hooksPath .githooks`.

Findings residuais (ação manual obrigatória):
- **H-01**: rotacionar AMI secret, PJSIP password, Splunk password, Telegram
  bot token, HEC token — todos passaram pela session de desenvolvimento.
- **H-03**: APScheduler SQLAlchemyJobStore usa pickle (RCE se DB substituído).
  Mitigação: `chmod 600 ~/lembrete-data/lembrete.db`.
- **M-01**: `chmod 600 infra/.env`. Em filesystem `/mnt/c` o chmod é
  ignorado; pra proteção real, mover .env pra `~/.config/donna/.env`.

## Threat model

D.O.N.N.A. é um sistema **single-user, single-tenant** que roda inteiramente
local no WSL2 do dono. Não há multi-tenancy, não há autenticação de múltiplos
usuários, e não há exposição pra internet pública por design.

Mesmo assim, alguns itens importam:

## Onde estão os segredos

Todos os segredos vivem em **`infra/.env`** (gitignored). Inclui:

- `TELEGRAM_BOT_TOKEN` — controle total do bot. Se vazar, qualquer um manda
  mensagem como você.
- `TELEGRAM_CHAT_ID` — usado pra ACL: o bot só responde ao seu chat. Não é
  segredo por si só, mas combinado com o token vira ataque.
- `ASTERISK_AMI_SECRET` — controla o Asterisk via AMI. Se vazar e o AMI for
  alcançável, qualquer um origina chamadas a partir do seu Asterisk.
- `SPLUNK_PASSWORD` + `SPLUNK_HEC_TOKEN` — Splunk admin local.
- (Legado, não usado) `ANTHROPIC_API_KEY`.

Asterisk também tem segredos em `/etc/asterisk/manager.conf` e
`/etc/asterisk/pjsip.conf` no host (não no repo).

## Arquivos commitados são sanitizados

Antes de cada commit, o `*.sample` deve ter **placeholders** (`AMI_SECRET_PLACEHOLDER`,
`SECRETARIA_SECRET_PLACEHOLDER`) — nunca valores reais.

O `.env.example` tem `SPLUNK_PASSWORD=ChangeMeNow!2026` como placeholder, nunca
o real.

## Pre-commit recomendado

```bash
# Antes de qualquer commit, busca padrões de segredo conhecidos
# (patterns especificos pra evitar false-positive com mencoes textuais)
git diff --cached | grep -E 'sk-ant-[A-Za-z0-9_-]{20,}|[0-9]{8,10}:[A-Za-z0-9_-]{35}' \
  && echo "ABORT: segredo no diff"

# Confere que .env nao foi staged por engano
git diff --cached --name-only | grep -E '^\.env$|\.env\.[^e]' && echo "ABORT: .env staged"
```

O hook em `.githooks/pre-commit` faz isso automaticamente. Ative com:
```bash
git config core.hooksPath .githooks
```

## Reporting

Esse é um projeto pessoal. Se você bifurcou e quer reportar algo: abra issue
no repo do seu fork.

## Coisas que NÃO são protegidas pelo design

- Quem tem acesso ao seu WSL2 tem acesso a tudo (DB, áudios, .env).
- Quem tem acesso ao seu Telegram pessoal manda mensagem como você pro bot.
- Quem está na sua LAN consegue se registrar como `secretaria` no Asterisk
  se tiver a senha do pjsip.conf — defenda a senha do PJSIP.
