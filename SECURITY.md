# Security Policy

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
git diff --cached | grep -E 'sk-ant-|[0-9]{8,10}:[A-Za-z0-9_-]{35}' && echo "ABORT: segredo no diff"

# Confere que .env nao foi staged por engano
git diff --cached --name-only | grep -E '^\.env$|\.env\.[^e]' && echo "ABORT: .env staged"
```

## Reporting

Esse é um projeto pessoal. Se você bifurcou e quer reportar algo: abra issue
no repo do seu fork.

## Coisas que NÃO são protegidas pelo design

- Quem tem acesso ao seu WSL2 tem acesso a tudo (DB, áudios, .env).
- Quem tem acesso ao seu Telegram pessoal manda mensagem como você pro bot.
- Quem está na sua LAN consegue se registrar como `secretaria` no Asterisk
  se tiver a senha do pjsip.conf — defenda a senha do PJSIP.
