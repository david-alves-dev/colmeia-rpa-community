<#
.SYNOPSIS
    Integração dos robôs RPA com o Monitor de Robôs (Colmeia RPA), para
    Power Automate Desktop, UiPath e qualquer ferramenta que rode PowerShell.

.DESCRIPTION
    Envia um evento do robô ao painel. Chame no início da execução
    (-Status working), no fim (-Status success, com -Quantidade se o robô conta
    economia por item) e no tratamento de erro (-Status error, com a mensagem).

        powershell -NoProfile -ExecutionPolicy Bypass -File painel_robos.ps1 -Robo rpa_faturamento -Status working
        powershell -NoProfile -ExecutionPolicy Bypass -File painel_robos.ps1 -Robo rpa_faturamento -Status success -Quantidade 42

    Configuração por variáveis de ambiente (ou pelos parâmetros -Url e -Token):

        PAINEL_ROBOS_URL    endereço do monitor, ex.: https://suaempresa.seudominio.com.br
        PAINEL_ROBOS_TOKEN  token de API (Administração > Integração > Tokens de API)

    Nunca atrapalha o robô: não gera erro, espera no máximo 3 segundos e, se
    o painel estiver fora do ar, segue em frente. Um success/error que não
    chegou é reenviado em segundo plano (outro processo, sem janela) por até
    ~2 minutos, com o mesmo id_envio, para o painel não contar duas vezes.
    Se o painel pedir para esperar (limite excedido, HTTP 429), os envios
    daquele robô param pelo tempo pedido; se o painel não responder, os
    "working" param por 30 segundos.

    Para testar a configuração na máquina do robô:

        powershell -NoProfile -ExecutionPolicy Bypass -File painel_robos.ps1 -Testar -Robo rpa_faturamento

    Funciona no Windows PowerShell 5.1 (que vem no Windows) e no PowerShell 7.
    Use a versão mais recente, baixada em Administração > Integração, sem alterá-la.
#>
[CmdletBinding()]
param(
    [string]$Robo,
    [string]$Status,
    [string]$Mensagem,
    # text, so an empty tool variable doesn't break the call
    [string]$Quantidade,
    [string]$Url,
    [string]$Token,
    [switch]$Testar,
    # internal: the background resend of a success/error (base64 JSON)
    [string]$Reenviar
)

$VERSAO = '1.0'
$TIMEOUT_S = 3            # waiting for the answer when sending right away
$TIMEOUT_REENVIO_S = 10   # in the background the robot doesn't wait
$ESPERAS_REENVIO_S = @(2, 5, 15, 30, 60)
$PAUSA_FORA_DO_AR_S = 30
$ESPERA_429_PADRAO_S = 10
$ESPERA_429_MAX_S = 300
$MENSAGEM_MAX = 2000
$STATUS_VALIDOS = @('idle', 'working', 'success', 'error')

function Escrever-Aviso([string]$texto) {
    # Write-Host: Write-Host would mix into functions' return values,
    # and an error record makes tools treat the call as failed
    Write-Host "painel_robos: $texto"
}

function Iniciar-Http {
    # Windows PowerShell 5.1 (.NET Framework) may still default to TLS 1.0
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch {}
    try { Add-Type -AssemblyName System.Net.Http -ErrorAction Stop } catch {}
}

function Novo-Cliente([int]$timeout) {
    $cliente = New-Object System.Net.Http.HttpClient
    $cliente.Timeout = [TimeSpan]::FromSeconds($timeout)
    $plataforma = 'Windows'
    if ($PSVersionTable.PSVersion.Major -ge 6 -and -not $IsWindows) { $plataforma = [string]$PSVersionTable.OS }
    # a User-Agent of our own: Cloudflare in front of the panel blocks some defaults (error code 1010)
    $agente = "painel-robos-ps/$VERSAO (PowerShell $($PSVersionTable.PSVersion); $plataforma)"
    [void]$cliente.DefaultRequestHeaders.TryAddWithoutValidation('User-Agent', $agente)
    return $cliente
}

# One request. Returns @{ Codigo (0 = no answer); Corpo; Espera (Retry-After s); Erro }.
function Enviar-Http([string]$metodo, [string]$endereco, [string]$token, [string]$json, [int]$timeout) {
    $cliente = $null
    try {
        $cliente = Novo-Cliente $timeout
        $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::new($metodo)), $endereco
        if ($token) { [void]$req.Headers.TryAddWithoutValidation('X-Token', $token) }
        if ($null -ne $json) {
            $req.Content = New-Object System.Net.Http.StringContent $json, ([Text.Encoding]::UTF8), 'application/json'
        }
        $resp = $cliente.SendAsync($req).GetAwaiter().GetResult()
        $corpo = ''
        try { $corpo = $resp.Content.ReadAsStringAsync().GetAwaiter().GetResult() } catch {}
        $espera = $null
        try {
            if ($resp.Headers.RetryAfter -and $resp.Headers.RetryAfter.Delta) { $espera = $resp.Headers.RetryAfter.Delta.TotalSeconds }
        } catch {}
        return @{ Codigo = [int]$resp.StatusCode; Corpo = $corpo; Espera = $espera; Erro = $null }
    } catch {
        $e = $_.Exception
        while ($e.InnerException) { $e = $e.InnerException }
        $motivo = $e.Message
        if ($e -is [OperationCanceledException] -or $e -is [TimeoutException]) {
            $motivo = "o painel não respondeu em $timeout segundos"
        }
        return @{ Codigo = 0; Corpo = ''; Espera = $null; Erro = $motivo }
    } finally {
        if ($cliente) { $cliente.Dispose() }
    }
}

# What an HTTP error from the panel means and what to do about it.
function Explicar-Recusa([int]$codigo, [string]$corpo, [string]$robo) {
    if (-not $corpo) { $corpo = '' }
    $corpo = $corpo.Trim()
    if ($corpo.Length -gt 200) { $corpo = $corpo.Substring(0, 200) }
    switch ($codigo) {
        401 { return 'token ausente, inválido ou revogado: confira PAINEL_ROBOS_TOKEN (crie outro em Administração > Integração > Tokens de API)' }
        403 {
            if ($corpo -match '1010') { return 'bloqueado pelo Cloudflare antes de chegar ao painel (error code 1010). Não é problema de token: use a versão mais recente do painel_robos.ps1' }
            return "acesso bloqueado antes de chegar ao painel (HTTP 403): $corpo"
        }
        404 { return "robô '$robo' não cadastrado neste cliente: confira o ID em Administração > Robôs" }
        422 { return "evento inválido (HTTP 422): $corpo" }
    }
    return "HTTP ${codigo}: $corpo"
}

# ---- state between calls (each call is a new process) -------------------------

function Pasta-Estado {
    $pasta = Join-Path ([IO.Path]::GetTempPath()) 'painel_robos'
    if (-not (Test-Path $pasta)) { [void](New-Item -ItemType Directory -Path $pasta -Force) }
    return $pasta
}

function Arquivo-Estado([string]$tipo, [string]$chave) {
    $nome = $tipo + '-' + ($chave -replace '[^A-Za-z0-9]', '_') + '.txt'
    return Join-Path (Pasta-Estado) $nome
}

function Pausado-Ate([string]$arquivo) {
    try {
        if (Test-Path $arquivo) {
            $ate = [long](Get-Content -Path $arquivo -TotalCount 1)
            return $ate -gt [DateTime]::UtcNow.Ticks
        }
    } catch {}
    return $false
}

function Pausar([string]$arquivo, [double]$segundos) {
    try { Set-Content -Path $arquivo -Value ([DateTime]::UtcNow.AddSeconds($segundos).Ticks) } catch {}
}

function Retomar([string]$arquivo) {
    try { if (Test-Path $arquivo) { Remove-Item -Path $arquivo -Force } } catch {}
}

# ---- sending -----------------------------------------------------------------

# One attempt: "ok", "falha" (network, timeout, 5xx: worth trying again),
# "limite" (429) or "recusado" (wrong token or robot id...).
function Enviar-Evento([string]$url, [string]$token, [string]$robo, [string]$json, [int]$timeout) {
    $r = Enviar-Http 'POST' "$url/api/eventos" $token $json $timeout
    $pausa = Arquivo-Estado 'pausa' $url
    if ($r.Codigo -eq 0 -or $r.Codigo -in 502, 503, 504) {
        $motivo = $r.Erro
        if (-not $motivo) { $motivo = "HTTP $($r.Codigo)" }
        Pausar $pausa $PAUSA_FORA_DO_AR_S
        Escrever-Aviso "não foi possível enviar o evento ao monitor: $motivo"
        return 'falha'
    }
    Retomar $pausa
    if ($r.Codigo -ge 200 -and $r.Codigo -lt 300) { return 'ok' }
    if ($r.Codigo -eq 429) {
        $espera = $ESPERA_429_PADRAO_S
        if ($r.Espera) { $espera = [Math]::Min([Math]::Max($r.Espera, 1), $ESPERA_429_MAX_S) }
        Pausar (Arquivo-Estado 'limite' "$url|$robo") $espera
        Escrever-Aviso "limite de eventos excedido para o robô $robo; envios pausados por $([int]$espera) s. Confira se o robô não está enviando eventos em loop."
        return 'limite'
    }
    Escrever-Aviso ("monitor recusou o evento: " + (Explicar-Recusa $r.Codigo $r.Corpo $robo))
    return 'recusado'
}

function Caminho-PowerShell {
    # the running host may be a robot (UiPath's Invoke Power Shell): never relaunch it
    if ($env:SystemRoot) {
        $windows = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        if (Test-Path $windows) { return $windows }
    }
    try {
        $atual = (Get-Process -Id $PID).Path
        if ($atual -and ([IO.Path]::GetFileNameWithoutExtension($atual) -in 'pwsh', 'powershell')) { return $atual }
    } catch {}
    $pwsh = Get-Command pwsh -ErrorAction SilentlyContinue
    if ($pwsh) { return $pwsh.Source }
    return $null
}

# Hands a success/error that didn't arrive to a background process, so the
# robot goes on right away.
function Reenviar-Em-Segundo-Plano([string]$url, [string]$token, [string]$json) {
    try {
        $exe = Caminho-PowerShell
        if (-not $exe -or -not $PSCommandPath) { return $false }
        # url and token go by the environment, not on the command line
        $env:PAINEL_ROBOS_URL = $url
        $env:PAINEL_ROBOS_TOKEN = $token
        $dados = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
        $argumentos = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Reenviar', $dados)
        $opcoes = @{ FilePath = $exe; ArgumentList = $argumentos }
        if ($PSVersionTable.PSVersion.Major -lt 6 -or $IsWindows) { $opcoes.WindowStyle = 'Hidden' }
        Start-Process @opcoes | Out-Null
        return $true
    } catch {
        Escrever-Aviso "não foi possível agendar o reenvio: $($_.Exception.Message)"
        return $false
    }
}

function Rodar-Reenvio([string]$dados) {
    $url = ([string]$env:PAINEL_ROBOS_URL).TrimEnd('/')
    $token = [string]$env:PAINEL_ROBOS_TOKEN
    $json = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($dados))
    $robo = ($json | ConvertFrom-Json).robo_id
    foreach ($espera in $ESPERAS_REENVIO_S) {
        Start-Sleep -Seconds $espera
        if (Pausado-Ate (Arquivo-Estado 'limite' "$url|$robo")) { return }
        if ((Enviar-Evento $url $token $robo $json $TIMEOUT_REENVIO_S) -ne 'falha') { return }
    }
    Escrever-Aviso "evento do robô $robo não foi entregue depois de várias tentativas"
}

function Configuracao {
    $u = $Url
    if (-not $u) { $u = $env:PAINEL_ROBOS_URL }
    $t = $Token
    if (-not $t) { $t = $env:PAINEL_ROBOS_TOKEN }
    return @{ Url = ([string]$u).Trim().TrimEnd('/'); Token = ([string]$t).Trim() }
}

function Enviar([string]$robo, [string]$status, [string]$mensagem, [string]$quantidade) {
    $status = ([string]$status).Trim().ToLower()
    $robo = ([string]$robo).Trim()
    if (-not $robo) { Escrever-Aviso 'informe o ID do robô em -Robo'; return }
    if ($status -notin $STATUS_VALIDOS) { Escrever-Aviso "status inválido: '$status' (use working, success, error ou idle)"; return }
    $cfg = Configuracao
    if (-not $cfg.Url -or -not $cfg.Token) {
        Escrever-Aviso 'PAINEL_ROBOS_URL e PAINEL_ROBOS_TOKEN precisam estar definidas; o evento não foi enviado ao painel'
        return
    }
    if (Pausado-Ate (Arquivo-Estado 'limite' "$($cfg.Url)|$robo")) { return }

    $corpo = @{ robo_id = $robo; status = $status; id_envio = [guid]::NewGuid().ToString('N') }
    $mensagem = ([string]$mensagem).Trim()
    if ($mensagem) {
        if ($mensagem.Length -gt $MENSAGEM_MAX) { $mensagem = $mensagem.Substring(0, $MENSAGEM_MAX) }
        $corpo.mensagem = $mensagem
    }
    $quantidade = ([string]$quantidade).Trim()
    if ($quantidade) {
        $numero = 0L
        if ([long]::TryParse(($quantidade -replace '[.,]\d*$', ''), [ref]$numero)) { $corpo.quantidade = [Math]::Max(0L, $numero) }
        else { Escrever-Aviso "quantidade inválida: '$quantidade'" }
    }
    $json = $corpo | ConvertTo-Json -Compress
    $final = $status -in 'success', 'error'

    if (Pausado-Ate (Arquivo-Estado 'pausa' $cfg.Url)) {
        # the panel didn't answer a moment ago: don't make the robot wait again
        if ($final) { [void](Reenviar-Em-Segundo-Plano $cfg.Url $cfg.Token $json) }
        return
    }
    $resultado = Enviar-Evento $cfg.Url $cfg.Token $robo $json $TIMEOUT_S
    if ($resultado -eq 'falha' -and $final) { [void](Reenviar-Em-Segundo-Plano $cfg.Url $cfg.Token $json) }
}

# ---- configuration test ------------------------------------------------------

function Diagnosticar([string]$robo) {
    function ok([string]$texto) { Write-Host "[ok]   $texto" }
    function erro([string]$texto, [string]$dica) {
        Write-Host "[ERRO] $texto"
        if ($dica) { Write-Host "       $dica" }
    }

    Write-Host "painel_robos.ps1 $VERSAO (PowerShell $($PSVersionTable.PSVersion))"
    $robo = ([string]$robo).Trim()
    if (-not $robo) { erro 'informe o ID do robô' 'ex.: -Testar -Robo rpa_faturamento'; return $false }
    $cfg = Configuracao
    if (-not $cfg.Url) { erro 'PAINEL_ROBOS_URL não está definida' 'defina o endereço do painel, ex.: https://suaempresa.seudominio.com.br'; return $false }
    if (-not $cfg.Token) { erro 'PAINEL_ROBOS_TOKEN não está definida' 'crie um token em Administração > Integração > Tokens de API'; return $false }
    $inicio = $cfg.Token
    if ($inicio.Length -gt 10) { $inicio = $inicio.Substring(0, 10) }
    ok "variáveis definidas: $($cfg.Url) (token $inicio...)"
    if ($cfg.Url -notmatch '^(https://|http://localhost|http://127\.0\.0\.1)') {
        erro 'o endereço deve começar com https://' "use https://... no lugar de $($cfg.Url)"
        return $false
    }

    # 1. reaching the panel (DNS, proxy, certificate, Cloudflare)
    $r = Enviar-Http 'GET' "$($cfg.Url)/api/saude" $null $null 10
    if ($r.Codigo -eq 0) {
        erro "não foi possível alcançar o painel: $($r.Erro)" 'confira o endereço em PAINEL_ROBOS_URL e se a rede permite acesso a ele (proxy, firewall, certificado)'
        return $false
    }
    if ($r.Codigo -ge 300) { erro 'o painel respondeu com erro' (Explicar-Recusa $r.Codigo $r.Corpo $robo); return $false }
    ok 'painel alcançado'

    # 2. token and robot id, with a test run
    foreach ($status in 'working', 'success') {
        $json = @{ robo_id = $robo; status = $status; mensagem = 'Teste de integração' } | ConvertTo-Json -Compress
        $r = Enviar-Http 'POST' "$($cfg.Url)/api/eventos" $cfg.Token $json 10
        if ($r.Codigo -eq 0) { erro "falha ao enviar o evento ${status}: $($r.Erro)" ''; return $false }
        if ($r.Codigo -ge 300) { erro "o painel recusou o evento $status" (Explicar-Recusa $r.Codigo $r.Corpo $robo); return $false }
        if ($status -eq 'working') { Start-Sleep -Seconds 1 }  # time to see it working in the office
    }
    ok "token e robô '$robo' aceitos: o robô aparece no escritório com um sucesso de teste"
    return $true
}

# ---- main --------------------------------------------------------------------

try {
    Iniciar-Http
    if ($Reenviar) {
        Rodar-Reenvio $Reenviar
    } elseif ($Testar) {
        if (Diagnosticar $Robo) { exit 0 } else { exit 1 }
    } else {
        Enviar $Robo $Status $Mensagem $Quantidade
    }
} catch {
    # never break the robot
    Escrever-Aviso "erro inesperado: $($_.Exception.Message)"
}
