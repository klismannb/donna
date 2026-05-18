# Pós-reboot — checklist da Donna

Depois de reiniciar o computador, isto aqui te ajuda a confirmar que tudo voltou.

## Resumo do que deve subir sozinho

| Componente | Como sobe | Onde checar |
|---|---|---|
| WSL2 + Ubuntu | Você abre o terminal Ubuntu (ou Windows Terminal) | `wsl -l -v` no PowerShell |
| Docker Desktop | Auto-start no boot (se você marcou na instalação) | Ícone na bandeja do Windows |
| Asterisk | systemd no WSL2 | `sudo systemctl status asterisk` |
| Containers (ollama, tts, stt, splunk) | `restart: unless-stopped` no compose | `docker ps` |
| Donna (lembrete-bot) | systemd --user com linger | `systemctl --user status lembrete-bot` |

## Checklist passo a passo

### 1. WSL2 está vivo?

PowerShell no Windows:

```powershell
wsl -l -v
```

Esperado: `Ubuntu  Running  2` (ou seu nome de distro).

Se estiver `Stopped`, abra o terminal Ubuntu — ele sobe automaticamente.

### 2. Asterisk respondendo?

No WSL2:

```bash
sudo systemctl status asterisk
sudo asterisk -rx 'pjsip show contacts'
```

Esperado:
- systemd diz `active (running)`
- O contact `secretaria/sip:...` aparece como `Avail`

Se Asterisk não subiu:
```bash
sudo systemctl start asterisk
```

Se o ramal `secretaria` não está `Avail`, espera ~30s (PAP/MicroSIP precisa re-registrar) e roda de novo.

### 3. Docker Desktop está rodando?

Olha o ícone na bandeja do Windows. Se não estiver, abre Docker Desktop manualmente. Espera ele ficar verde (~30-60s).

No WSL2:

```bash
docker ps
```

Esperado: 4 containers `Up` — `lembrete-splunk`, `lembrete-ollama`, `lembrete-tts`, `lembrete-stt`. Se algum falhou:

```bash
cd "/mnt/c/Users/klism/OneDrive/Documentos/Claude/Projects/Sistema de Lembrete/infra"
docker compose up -d
```

### 4. Modelo Ollama carregado?

```bash
curl -s http://localhost:11434/api/tags | python3 -m json.tool
```

Esperado: lista incluindo `llama3.1:8b`. Se vazio (acontece raramente — Ollama esquece o modelo carregado em memória):

```bash
docker exec lembrete-ollama ollama run llama3.1:8b "pong"
```

Isso re-carrega o modelo em memória.

### 5. Splunk respondendo?

```bash
curl -s http://localhost:8088/services/collector/health
```

Esperado: `{"text":"HEC is healthy",...}`.

Se o token HEC se perdeu (Ansible playbook reseta no boot do Splunk às vezes), re-roda:

```bash
cd "/mnt/c/Users/klism/OneDrive/Documentos/Claude/Projects/Sistema de Lembrete/infra"
bash splunk/setup-hec.sh
```

E se o token mudou, atualiza no `.env` e reinicia a Donna:

```bash
systemctl --user restart lembrete-bot
```

### 6. Donna está viva?

```bash
systemctl --user status lembrete-bot
journalctl --user -u lembrete-bot --since '2min ago' | tail -30
```

Esperado:
- `Active: active (running)`
- Logs recentes com `bot_starting`, `ami_connected`, `scheduler_started`

Se está down:

```bash
systemctl --user start lembrete-bot
```

Se quebrou com erro, vê o stack:

```bash
journalctl --user -u lembrete-bot --since '5min ago'
```

## Smoke test rápido (opcional, mas recomendado)

Manda no Telegram:

```
/lista
```

Donna responde. Se responder, tá viva.

Se quiser teste end-to-end completo, cadastra um lembrete pra ~3min daqui com antecedência 1m. Espera o telefone tocar e atende.

## Se algo NÃO subir sozinho

### Asterisk não auto-inicia no WSL2

Confirma que tem systemd:

```bash
ps -p 1 -o comm=
```

Esperado: `systemd`. Se vier `init` ou outra coisa, falta habilitar:

```bash
sudo nano /etc/wsl.conf
```

Adiciona/garante:
```ini
[boot]
systemd=true
```

No PowerShell:
```powershell
wsl --shutdown
```

Reabre Ubuntu. Aí:

```bash
sudo systemctl enable asterisk
```

### Donna não auto-inicia

```bash
# Confirma que está habilitada
systemctl --user is-enabled lembrete-bot

# Habilita se não tiver
systemctl --user enable lembrete-bot

# Linger (rodar sem sessão ativa)
sudo loginctl enable-linger $USER
```

### Containers Docker não auto-iniciam

Docker Desktop precisa estar configurado pra **iniciar com o Windows** (Settings → General → "Start Docker Desktop when you sign in"). Marca isso uma vez.

Os containers do compose já têm `restart: unless-stopped`, então sobem sozinhos quando o Docker daemon volta.

## Ordem de dependência (pra debug)

```
Windows boot
  ↓
WSL2 (Ubuntu) sobe via Docker Desktop ou ao abrir terminal
  ↓
systemd dentro do WSL2 inicia
  ↓
asterisk.service inicia
  ↓
PAP / MicroSIP re-registram (~30s)
  ↓
Docker Desktop sobe containers (splunk, ollama, tts, stt)
  ↓
lembrete-bot.service inicia (espera 5s pra rede estabilizar)
  ↓
Bot conecta no AMI (Asterisk) e no Ollama/TTS/STT/Splunk
  ↓
Polling do Telegram ativo, scheduler retoma jobs do SQLite
```

Se algum elo quebrar, o link de baixo falha. Vai conferindo de cima pra baixo.
