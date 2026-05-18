# D.O.N.N.A. — Fase 0 (Setup)

> Objetivo: deixar o ambiente respondendo a `originate` manual no Asterisk antes
> de qualquer linha de código da Donna. Conforme DESIGN.md seção 7, **não
> pular pra Fase 1 sem isso funcionando**.

Cada passo tem um **checkpoint** — só avança quando ele passar. Se algum falhar,
me chama com a saída do comando.

---

## Passo 1 — Habilitar WSL2 + Ubuntu 24.04 LTS

### O que fazer (no Windows, PowerShell como administrador)

```powershell
wsl --install -d Ubuntu
wsl --set-default-version 2
```

Se o `wsl --install` falhar com "componente opcional não habilitado", rode antes:

```powershell
dism.exe /online /enable-feature /featurename:Microsoft-Windows-Subsystem-Linux /all /norestart
dism.exe /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart
```

…e reinicia.

Depois do primeiro boot do Ubuntu, ele pede usuário e senha. Anota.

> **Nota sobre o nome da distro:** este guia assume que sua distro chama
> `Ubuntu` (default da Microsoft Store, atualmente Ubuntu 24.04 LTS).
> Se você criou explicitamente `Ubuntu-24.04`, troque `Ubuntu` por
> `Ubuntu-24.04` nos comandos `wsl -d ...` daqui pra frente. Evite manter
> as duas distros instaladas ao mesmo tempo — confunde o Docker Desktop.

### Checkpoint 1

No PowerShell:

```powershell
wsl --version
wsl -l -v
```

Esperado: `WSL version: 2.x.x` e `Ubuntu` na lista com `STATE Running` e `VERSION 2`.

---

## Passo 2 — Modo de rede WSL2 (importante pra Asterisk)

WSL2 vem com NAT por padrão. Pra SIP/RTP funcionar com softphone fora do
Windows, **escolha um dos dois caminhos**:

### Caminho A (preferido, Windows 11 24H2+): `networkingMode = mirrored`

Cria/edita `C:\Users\<seu-user>\.wslconfig`:

```ini
[wsl2]
networkingMode=mirrored
firewall=true
dnsTunneling=true
autoProxy=true
```

Reinicia o WSL:

```powershell
wsl --shutdown
```

Abre Ubuntu de novo. Com mirrored, o IP do Ubuntu é o **mesmo do Windows** — sem
port forwarding.

### Caminho B (fallback, Windows 10 ou se mirrored der problema): port forwarding

Roda `infra/wsl-scripts/port-forward.ps1` como administrador. Atenção: o
portproxy do `netsh` cobre SIP/TCP mas **não funciona pra UDP**. Pra teste, use
softphone **no próprio Windows** (assim você bate em `localhost` que via WSL2
chega no Ubuntu).

### Checkpoint 2

No Ubuntu (WSL):

```bash
hostname -I
ip route show default
```

Com **mirrored**: o IP é o mesmo do Windows na LAN. Com **NAT**: é algo como `172.x.x.x`.

---

## Passo 3 — Docker Desktop com integração WSL2

1. Baixar https://www.docker.com/products/docker-desktop/
2. Instalar.
3. Em Settings → General: marcar **"Use the WSL 2 based engine"**.
4. Em Settings → Resources → WSL Integration: ligar pra sua distro (`Ubuntu` no caso default).
5. Reiniciar Docker Desktop.

### Checkpoint 3

No Ubuntu (WSL):

```bash
docker --version
docker compose version
docker run --rm hello-world
```

Os três têm que retornar OK.

---

## Passo 4 — Instalar Asterisk dentro do WSL2

### Antes de rodar o script

```bash
cd "/mnt/c/Users/klism/OneDrive/Documentos/Claude/Projects/Sistema de Lembrete"
```

Edita **dois** placeholders:

- `infra/asterisk-config/manager.conf.sample` → troca `AMI_SECRET_PLACEHOLDER` por um segredo forte.
- `infra/asterisk-config/pjsip.conf.sample` → troca `SECRETARIA_SECRET_PLACEHOLDER` por outro segredo forte.

Guarda esses dois — vão no `.env` depois.

### Rodar o setup

```bash
bash infra/wsl-scripts/asterisk-setup.sh
```

O script:

1. `apt install asterisk asterisk-core-sounds-pt-br`.
2. Faz backup dos `.conf` originais.
3. Pergunta se você já editou os placeholders.
4. Copia os configs do projeto pra `/etc/asterisk/`.
5. Cria os diretórios `/var/lib/asterisk/sounds/lembrete/` e `/var/spool/asterisk/lembrete-respostas/`.
6. Sobe o serviço.

### Atenção: systemd no WSL2

WSL2 antigo não tinha systemd. Versões recentes têm — confere com `systemctl --version`.
Se não tiver, edita `/etc/wsl.conf` (no Ubuntu, como root):

```ini
[boot]
systemd=true
```

E roda no PowerShell:

```powershell
wsl --shutdown
```

Próxima abertura do Ubuntu já vem com systemd.

### Checkpoint 4

```bash
sudo asterisk -rx 'core show version'
sudo asterisk -rx 'pjsip show endpoints'
sudo asterisk -rx 'manager show users'
```

Esperado: versão impressa, endpoint `secretaria` listado, usuário `lembrete-bot` listado.

---

## Passo 5 — Registrar um softphone na "secretaria"

**Recomendação**: instale [MicroSIP](https://www.microsip.org/) no Windows
mesmo. Leve, gratuito, funciona perfeito pro nosso caso de teste.

Configuração no MicroSIP (Account → Add):

| Campo               | Valor                                              |
|---------------------|----------------------------------------------------|
| Account name        | secretaria                                         |
| SIP server          | `localhost` (se mirrored) **ou** IP do WSL (NAT)   |
| SIP proxy           | (vazio)                                            |
| Username            | `secretaria`                                       |
| Domain              | mesmo do SIP server                                |
| Login               | `secretaria`                                       |
| Password            | o `SECRETARIA_SECRET_PLACEHOLDER` que você trocou  |
| Display name        | Secretaria                                         |
| Voicemail number    | (vazio)                                            |
| Transport           | UDP                                                |

### Checkpoint 5a — registrou?

No console do Asterisk:

```bash
sudo asterisk -rvvv
```

Você deve ver linhas como:

```
Contact secretaria/sip:secretaria@... has been created
Endpoint secretaria is now Reachable
```

Confirma com:

```
pjsip show contacts
```

A coluna `Status` precisa estar `Avail`.

### Checkpoint 5b — chamada de teste

Antes, edita temporariamente no `/etc/asterisk/pjsip.conf` o `context` do
endpoint `secretaria` pra `internal-test`. Recarrega:

```bash
sudo asterisk -rx 'pjsip reload'
sudo asterisk -rx 'dialplan reload'
```

No MicroSIP, disca `999`. Deve atender, tocar um beep e o "Thank you" do Asterisk.

> **Quando isso funcionar, volta o `context` pra `lembretes-out`** — é o de Fase 1.

---

## Passo 6 — Originate manual via AMI (esse é O checkpoint da Fase 0)

Esse teste prova que **um processo externo consegue mandar o Asterisk ligar**.
Sem isso, nada do bot vai funcionar.

No Ubuntu:

```bash
{
  echo "Action: Login"
  echo "Username: lembrete-bot"
  echo "Secret: <o segredo que voce poe no manager.conf>"
  echo ""
  sleep 1
  echo "Action: Originate"
  echo "Channel: PJSIP/secretaria"
  echo "Context: internal-test"
  echo "Exten: 999"
  echo "Priority: 1"
  echo "Async: true"
  echo ""
  sleep 5
  echo "Action: Logoff"
  echo ""
} | nc -q 1 127.0.0.1 5038
```

> Se não tiver `nc`: `sudo apt install netcat-openbsd`.

### Checkpoint 6

O softphone tem que **tocar**. Atende e ouve o beep. Resposta esperada no
output do `nc`:

```
Response: Success
Message: Originate successfully queued
```

Se isso funcionar, **Fase 0 está completa**. Volta o `context` pra `lembretes-out`.

---

## Passo 7 — Splunk + HEC

```bash
cd infra
cp .env.example .env
# editar .env: definir pelo menos SPLUNK_PASSWORD (>= 8 chars).
# SPLUNK_HEC_TOKEN pode ficar vazio — o script gera.

docker compose up -d splunk
# primeiro boot demora uns 60-90s (esta criando indices, hashes etc.)
docker logs -f lembrete-splunk
# espera ate ver "Ansible playbook complete, ..."

bash splunk/setup-hec.sh
```

Acessa http://localhost:8000 → login `admin` / `$SPLUNK_PASSWORD`.

### Checkpoint 7

Manda um evento de teste (substitui `<TOKEN>` pelo que o setup-hec imprimiu, ou
o do `.env`).

> **Pegadinha:** o sourcetype `_json` faz o Splunk parsear o valor de `event`
> como JSON. Por isso `event` precisa ser um **objeto**, não uma string. Se
> mandar `"event":"ping"`, o Splunk loga `JsonLineBreaker parsing error:
> Unexpected character 'p'` e o evento é descartado.

```bash
curl -sk http://localhost:8088/services/collector \
  -H "Authorization: Splunk <TOKEN>" \
  -d '{"event":{"msg":"ping","level":"INFO"},"sourcetype":"_json","index":"lembrete"}'
```

No Splunk Web (Apps → Search & Reporting), busca:

```
index=lembrete
```

Deve aparecer o evento com `msg: ping` e `level: INFO`.

---

## Fase 0 — pronto?

Checklist final:

- [ ] `wsl -l -v` → Ubuntu-24.04 rodando em WSL2
- [ ] `docker run hello-world` → ok
- [ ] `pjsip show endpoints` → secretaria listada
- [ ] Softphone registrou (`Reachable`)
- [ ] Disquei 999 e ouvi beep
- [ ] `Originate` via AMI fez o telefone tocar
- [ ] Splunk acessível em http://localhost:8000
- [ ] Evento `ping` apareceu em `index=lembrete`

Tudo marcado? Pode partir pra **Fase 1**.

---

## Troubleshooting comum

**Softphone não registra (`Unavailable`)**
- Confere `sudo asterisk -rx 'pjsip show endpoints'`.
- Confere senha no MicroSIP === senha no `pjsip.conf`.
- Confere firewall do Windows liberou UDP 5060 (o `port-forward.ps1 enable` faz isso).
- No console Asterisk: `pjsip set logger on` e tenta registrar de novo — vê o handshake.

**Softphone registra mas chamada não chega**
- Quase sempre é RTP bloqueado. Confere range 10000-20000 UDP no firewall.
- No console Asterisk: `rtp set debug on`.

**AMI recusa conexão**
- `permit/deny` no `manager.conf`. Adiciona o IP/range de onde o bot vai conectar.
- `nc 127.0.0.1 5038` tem que abrir e mostrar banner `Asterisk Call Manager/...`.

**WSL2 sem systemd**
- Adiciona `[boot] systemd=true` em `/etc/wsl.conf` e `wsl --shutdown`.

**Splunk não sobe**
- Aceitar a licença: precisa de **DUAS** flags no compose — `SPLUNK_START_ARGS=--accept-license` E `SPLUNK_GENERAL_TERMS=--accept-sgt-current-at-splunk-com`. A Splunk apertou os termos em 2025+.
- Senha curta demais: tem que ter >= 8 caracteres.
- `docker logs lembrete-splunk` mostra o playbook Ansible — costuma ser claro.

**HEC retorna `Success` mas evento não aparece**
- Pegadinha do sourcetype `_json`: o valor de `event` precisa ser um **objeto JSON**, não string. Se mandar `{"event":"ping"}`, o Splunk descarta com erro `JsonLineBreaker parsing error: Unexpected character`. O certo é `{"event":{"msg":"ping","level":"INFO"}}`.
- Container reiniciou recentemente: o Ansible roda no boot e pode resetar a config do HEC. Solução: re-rodar `bash splunk/setup-hec.sh` e atualizar `SPLUNK_HEC_TOKEN` no `.env`.

**HEC: "Empty reply from server"**
- Splunk ainda subindo (primeiro boot demora 60-120s; restart demora 30-60s). Espera o `curl http://localhost:8088/services/collector/health` retornar 200 antes de testar.
