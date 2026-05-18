# =============================================================================
# port-forward.ps1
# Encaminha SIP (5060/UDP) e RTP (10000-20000/UDP) do Windows -> WSL2.
#
# Quando usar:
#   - Windows 10, OU
#   - Windows 11 sem networkingMode=mirrored.
#
# Se voce esta no Windows 11 com mirrored (recomendado), este script
# NAO eh necessario. Veja FASE0_GUIA.md secao "Modo de rede WSL2".
#
# Uso:
#   Abrir PowerShell COMO ADMINISTRADOR e rodar:
#     Set-ExecutionPolicy -Scope Process Bypass
#     .\port-forward.ps1 -Action enable
#
#   Pra desfazer:
#     .\port-forward.ps1 -Action disable
#
# Observacao sobre RTP:
#   netsh portproxy SO funciona com TCP, nao UDP. Pra UDP precisamos
#   usar regras de firewall + roteamento. A solucao mais robusta:
#     - Habilitar bridge da rede no Hyper-V (mirrored), OU
#     - Rodar o softphone NO PROPRIO Windows (e nao em outra maquina)
#       quando o IP do WSL eh acessivel via localhost.
#
#   Este script faz o que da pra fazer com portproxy (SIP/TCP) e abre
#   o firewall pros ranges UDP. Pra que SIP/UDP + RTP funcionem cross-host,
#   o caminho recomendado eh mirrored networking.
# =============================================================================

param(
    [ValidateSet("enable","disable","status")]
    [string]$Action = "status"
)

function Get-WslIp {
    $ip = wsl -- hostname -I 2>$null
    if (-not $ip) { return $null }
    return ($ip -split ' ')[0].Trim()
}

function Enable-Forward {
    $wslIp = Get-WslIp
    if (-not $wslIp) {
        Write-Error "Nao consegui pegar o IP do WSL2. WSL esta rodando? Tente: wsl --status"
        exit 1
    }
    Write-Host "WSL2 IP detectado: $wslIp" -ForegroundColor Cyan

    Write-Host "Configurando portproxy SIP/TCP 5060 -> $wslIp..." -ForegroundColor Yellow
    netsh interface portproxy add v4tov4 listenport=5060 listenaddress=0.0.0.0 connectport=5060 connectaddress=$wslIp | Out-Null

    Write-Host "Abrindo firewall pra SIP/UDP 5060..." -ForegroundColor Yellow
    New-NetFirewallRule -DisplayName "WSL2 SIP UDP 5060" -Direction Inbound -Action Allow -Protocol UDP -LocalPort 5060 -ErrorAction SilentlyContinue | Out-Null
    New-NetFirewallRule -DisplayName "WSL2 SIP TCP 5060" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 5060 -ErrorAction SilentlyContinue | Out-Null

    Write-Host "Abrindo firewall pra RTP/UDP 10000-20000..." -ForegroundColor Yellow
    New-NetFirewallRule -DisplayName "WSL2 RTP UDP 10000-20000" -Direction Inbound -Action Allow -Protocol UDP -LocalPort 10000-20000 -ErrorAction SilentlyContinue | Out-Null

    Write-Host "Abrindo firewall pra AMI 5038..." -ForegroundColor Yellow
    New-NetFirewallRule -DisplayName "WSL2 AMI 5038" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 5038 -ErrorAction SilentlyContinue | Out-Null

    Write-Host ""
    Write-Host "Pronto. Estado atual:" -ForegroundColor Green
    netsh interface portproxy show v4tov4
}

function Disable-Forward {
    Write-Host "Removendo portproxy 5060..." -ForegroundColor Yellow
    netsh interface portproxy delete v4tov4 listenport=5060 listenaddress=0.0.0.0 2>$null

    Write-Host "Removendo regras de firewall..." -ForegroundColor Yellow
    Remove-NetFirewallRule -DisplayName "WSL2 SIP UDP 5060" -ErrorAction SilentlyContinue
    Remove-NetFirewallRule -DisplayName "WSL2 SIP TCP 5060" -ErrorAction SilentlyContinue
    Remove-NetFirewallRule -DisplayName "WSL2 RTP UDP 10000-20000" -ErrorAction SilentlyContinue
    Remove-NetFirewallRule -DisplayName "WSL2 AMI 5038" -ErrorAction SilentlyContinue

    Write-Host "Removido." -ForegroundColor Green
}

function Show-Status {
    Write-Host "=== portproxy v4tov4 ===" -ForegroundColor Cyan
    netsh interface portproxy show v4tov4
    Write-Host ""
    Write-Host "=== Regras de firewall WSL2 ===" -ForegroundColor Cyan
    Get-NetFirewallRule -DisplayName "WSL2 *" -ErrorAction SilentlyContinue | Select-Object DisplayName, Enabled, Direction, Action
    Write-Host ""
    $wslIp = Get-WslIp
    if ($wslIp) {
        Write-Host "WSL2 IP atual: $wslIp" -ForegroundColor Green
    } else {
        Write-Host "WSL2 nao detectado." -ForegroundColor Red
    }
}

# Checar admin
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($Action -ne "status" -and -not $isAdmin) {
    Write-Error "Precisa rodar como Administrador pra alterar portproxy/firewall."
    exit 1
}

switch ($Action) {
    "enable"  { Enable-Forward }
    "disable" { Disable-Forward }
    "status"  { Show-Status }
}
