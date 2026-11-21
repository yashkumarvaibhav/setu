<#
.SYNOPSIS
  Multi-laptop Docker demo for Windows: start this laptop's registries and join them to the console.
  Linux and macOS use bin/setu-demo.sh, which has the same commands and join-code format.

.DESCRIPTION
  bin\setu-demo.cmd host insurance     a registry laptop: start it, print its join code
  bin\setu-demo.cmd console            the console laptop: start main (+ anpr theft), join everyone
  bin\setu-demo.cmd join               console: attach laptops that were late
  bin\setu-demo.cmd status             what is running, and which registries answer
  bin\setu-demo.cmd down               stop everything; data volumes are kept

  -Project NAME    Compose project (default setu-demo; use a new name for a clean start)
  -Ip ADDR         this laptop's Wi-Fi address, if the detected one is wrong
  -From FILE       a file of join codes to read, in addition to .demo\join*.txt
  -Rebuild         rebuild the image even if it looks current
  -NoBuild         never build; use the image that exists
  -OpenFirewall    (administrator) allow the registry ports in from the local subnet only

  It only automates the README runbook (docker compose up, write-token, connect). Nothing
  here reads a database credential, and write keys travel on stdin, never on a command line.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)][string]$Command = 'help',
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Roles = @(),
    [string]$Project = 'setu-demo',
    [string]$Ip = '',
    [string]$From = '',
    [switch]$Rebuild,
    [switch]$NoBuild,
    [switch]$OpenFirewall
)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$ComposeFile = 'compose.demo.yaml'
$Image = 'setu-demo:local'
$Sources = @('anpr', 'theft', 'morth', 'insurance', 'rto')
# Not named $Ports: variable names are case-insensitive, so a local $ports (the list of ports
# a command opens) would shadow this table inside every function it calls.
$RegistryPort = @{ anpr = 7101; insurance = 7102; rto = 7103; theft = 7104; morth = 7105 }
$script:Rc = 0

function Say([string]$m) { Write-Host "==> $m" }
function Warn([string]$m) { Write-Host "  ! $m" -ForegroundColor Yellow }
function Die([string]$m) { throw $m }

# -- native-command helpers (Windows PowerShell 5.1 turns native stderr into errors) ----------

# Native output is shown with Write-Host, not left in the pipeline (a function's pipeline
# output would become its return value) and not Out-Host (which a `> log.txt` cannot capture).
function Write-Lines { process { Write-Host $_ } }

function Invoke-Docker {            # visible output; throws on a non-zero exit
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & docker @args | Write-Lines; $rc = $LASTEXITCODE } finally { $ErrorActionPreference = $old }
    if ($rc -ne 0) { throw "docker $($args -join ' ') failed (exit $rc)" }
}

function Get-DockerText {           # captured stdout; never throws; exit code in $script:Rc
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & docker @args 2>$null; $script:Rc = $LASTEXITCODE } finally { $ErrorActionPreference = $old }
    if ($null -eq $out) { return '' }
    return (($out | Out-String).Trim())
}

function Invoke-Compose { Invoke-Docker compose -p $Project -f $ComposeFile @args }
function Invoke-ComposeMain {       # the console's compose needs the operator-login env file
    Invoke-Docker compose -p $Project --env-file .demo/runtime.env -f $ComposeFile @args
}
function Get-ComposeText { Get-DockerText compose -p $Project -f $ComposeFile @args }

# -- environment checks ----------------------------------------------------------------------

function Assert-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Die 'docker is not installed (Docker Desktop, Linux-container mode)'
    }
    [void](Get-DockerText info)
    if ($script:Rc -ne 0) { Die "Docker Desktop is not running. Start it, wait for 'Engine running', retry." }
    [void](Get-DockerText compose version)
    if ($script:Rc -ne 0) { Die "Docker Compose v2 is missing ('docker compose version' fails)" }
}

function Test-PrivateIp([string]$a) {
    if ($a -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { return $false }
    $o = @($a.Split('.') | ForEach-Object { [int]$_ })
    if (@($o | Where-Object { $_ -gt 255 }).Count -gt 0) { return $false }
    return ($o[0] -eq 10) -or ($o[0] -eq 192 -and $o[1] -eq 168) -or
           ($o[0] -eq 172 -and $o[1] -ge 16 -and $o[1] -le 31) -or
           ($o[0] -eq 100 -and $o[1] -ge 64 -and $o[1] -le 127)   # VPN / Tailscale
}

function Get-LanIp {
    if ($Ip) {
        if (-not (Test-PrivateIp $Ip)) { Die "$Ip is not a private LAN address" }
        return $Ip
    }
    $found = @(Get-NetIPConfiguration -ErrorAction SilentlyContinue |
        Where-Object { $_.IPv4DefaultGateway -and $_.IPv4Address -and $_.NetAdapter.Status -eq 'Up' } |
        Where-Object { $_.InterfaceAlias -notmatch 'vEthernet|WSL|Docker|VirtualBox|VMware|Loopback|Bluetooth|Hyper-V' } |
        ForEach-Object { [pscustomobject]@{ Alias = $_.InterfaceAlias; Ip = [string]$_.IPv4Address[0].IPAddress } } |
        Where-Object { Test-PrivateIp $_.Ip })
    if ($found.Count -eq 0) { Die "could not find this laptop's Wi-Fi address; pass it with -Ip 10.x.x.x" }
    $wifi = @($found | Where-Object { $_.Alias -match 'Wi-?Fi|Wireless|WLAN' })
    $pick = if ($wifi.Count -gt 0) { $wifi[0] } else { $found[0] }
    if ($found.Count -gt 1) {
        $all = ($found | ForEach-Object { '{0}={1}' -f $_.Alias, $_.Ip }) -join ', '
        Warn "several networks are up ($all); using $($pick.Alias) $($pick.Ip). Wrong one? pass -Ip."
    }
    return $pick.Ip
}

function Get-SourceTag {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return '' }
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $rev = (& git -C $Root rev-parse HEAD 2>$null)
        if ($LASTEXITCODE -ne 0 -or -not $rev) { return '' }
        $dirty = (& git -C $Root status --porcelain --untracked-files=no 2>$null | Out-String).Trim()
    } finally { $ErrorActionPreference = $old }
    if ($dirty) { return "$rev-dirty" }
    return "$rev"
}

function Initialize-Image {
    $want = Get-SourceTag
    $short = if ($want.Length -ge 8) { $want.Substring(0, 8) } else { $want }
    [void](Get-DockerText image inspect $Image)
    if ($script:Rc -eq 0) {
        if ($NoBuild) { Say "using the existing image $Image"; return }
        if (-not $Rebuild) {
            if (-not $want) { Say 'using the existing image (no git here to compare)'; return }
            $labels = Get-DockerText image inspect -f '{{.Config.Labels}}' $Image
            $have = [regex]::Match($labels, 'setu\.source:([0-9a-f]+(-dirty)?)').Groups[1].Value
            if ($have -eq $want -and -not $want.EndsWith('-dirty')) { Say "image is current (code $short)"; return }
        }
    } elseif ($NoBuild) { Die "no image $Image and -NoBuild was given" }
    Say "building $Image from this checkout (code $short); the first build takes several minutes"
    if ($want) { Invoke-Docker build -t $Image --label "setu.source=$want" . } else { Invoke-Docker build -t $Image . }
}

function Assert-PortsFree([int[]]$ports) {
    foreach ($p in $ports) {
        $text = Get-DockerText ps --filter "publish=$p" --format '{{.Names}}|{{.Labels}}'
        if (-not $text) { continue }
        $first = ($text -split "`r?`n")[0]
        $name = ($first -split '\|')[0]
        $proj = [regex]::Match($first, 'com\.docker\.compose\.project=([^,|]+)').Groups[1].Value
        if ($proj -eq $Project) { continue }
        if ($proj) {
            Die ("port $p is held by '$name' from Compose project '$proj'. Stop it (its data is kept):`n" +
                 "    docker compose -p $proj -f $ComposeFile --profile `"*`" down")
        }
        Die "port $p is held by container '$name'. Stop it first."
    }
}

function Test-Running([string]$service) {
    $id = Get-DockerText ps -q --filter "label=com.docker.compose.project=$Project" `
        --filter "label=com.docker.compose.service=$service" --filter status=running
    return [bool]$id
}

function Get-WriteKey([string]$role) {
    $k = Get-ComposeText exec -T $role python -m manage.container write-token $role
    if ($k -notmatch '^[A-Za-z0-9_-]{43}$') { Die "$role did not return a write key (is it healthy? try: status)" }
    return $k
}

function Get-Roles([string[]]$default) {
    $list = @($Roles | ForEach-Object { $_ } | ForEach-Object { "$_" -split '[,\s]+' } | Where-Object { $_ })
    if ($list.Count -eq 0) { $list = $default }
    foreach ($r in $list) {
        if (-not $RegistryPort.ContainsKey($r)) { Die "'$r' is not a registry; choose from: $($Sources -join ' ')" }
    }
    return $list
}

function Open-Firewall([int[]]$ports) {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Die '-OpenFirewall needs an administrator PowerShell (right-click, Run as administrator)'
    }
    $name = "Setu demo ($Project)"
    Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -Protocol TCP `
        -LocalPort $ports -RemoteAddress LocalSubnet -Profile Any | Out-Null
    Say "firewall: allowed inbound TCP $($ports -join ',') from the local subnet only"
}

# -- host: a registry laptop -----------------------------------------------------------------

function Invoke-Host {
    $mine = @(Get-Roles @())
    if ($mine.Count -eq 0) { Die 'name the registries this laptop hosts, e.g.:  bin\setu-demo.cmd host insurance' }
    Assert-Docker
    $ip = Get-LanIp                       # cheap checks first: a typo should not cost a build
    $ports = @($mine | ForEach-Object { $RegistryPort[$_] })
    Assert-PortsFree $ports
    Initialize-Image
    if ($OpenFirewall) { Open-Firewall $ports }
    Say "starting $($mine -join ' ') (databases start with them; first start can take several minutes)"
    Invoke-Compose up -d --wait @mine
    New-Item -ItemType Directory -Force .demo | Out-Null
    Say 'join codes for the console laptop (secret: send privately, do not post or screenshot)'
    Write-Host ''
    foreach ($r in $mine) {
        $code = "SETU1:${r}:${ip}:$(Get-WriteKey $r)"
        Set-Content -Path ".demo\join-$r.txt" -Value $code -Encoding Ascii
        Write-Host "  $code"
    }
    Write-Host ''
    Say "this laptop is $ip; also saved to .demo\join-<registry>.txt"
    Say 'If the console cannot reach it: same Wi-Fi? firewall (-OpenFirewall)? see docs/demo-day-setup.md'
}

# -- join: attach registries to a running console --------------------------------------------

function ConvertFrom-JoinCode([string]$line) {
    $clean = $line.Trim([char]0xFEFF, ' ', "`t", "`r", "`n")
    $m = [regex]::Match($clean, '^SETU1:([a-z]+):([0-9.]+):([A-Za-z0-9_-]{43})$')
    if ($m.Success) { return [pscustomobject]@{ Role = $m.Groups[1].Value; Ip = $m.Groups[2].Value; Key = $m.Groups[3].Value } }
    return $null
}

function Read-Hidden([string]$prompt) {
    $s = Read-Host -AsSecureString $prompt
    $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }
}

function Test-Registry([string]$ip, [int]$port) {
    try { return ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 -Uri "http://${ip}:$port/health").StatusCode -eq 200) }
    catch { return $false }
}

function Connect-Registry([string]$role, [string]$ip, [string]$key) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $key | & docker compose -p $Project -f $ComposeFile exec -T main python -m manage.container connect $role $ip --key-stdin | Write-Lines
        $rc = $LASTEXITCODE
    } finally { $ErrorActionPreference = $old }
    return ($rc -eq 0)
}

function Invoke-Join {
    if (-not (Test-Running 'main')) { Die 'the console is not running; run: bin\setu-demo.cmd console' }
    $entries = @{}
    # 1. codes from files (later wins), 2. registries this laptop runs (win over files),
    # 3. anything still missing is asked for, hidden.
    $files = @(Get-ChildItem -Path .demo -Filter 'join*.txt' -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object { $_.FullName })
    if ($From) { $files += $From }
    foreach ($f in $files) {
        if (-not (Test-Path $f)) { continue }
        foreach ($line in (Get-Content -Path $f)) {
            $c = ConvertFrom-JoinCode $line
            if ($c) { $entries[$c.Role] = $c }
        }
    }
    $here = Get-LanIp
    foreach ($r in $Sources) {
        if (Test-Running $r) {
            $entries[$r] = [pscustomobject]@{ Role = $r; Ip = $here; Key = (Get-WriteKey $r) }
        }
    }
    if ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
        foreach ($r in $Sources) {
            if ($entries.ContainsKey($r)) { continue }
            $c = ConvertFrom-JoinCode (Read-Hidden "  join code for $r (Enter to skip)")
            if ($c) { $entries[$c.Role] = $c }
        }
    }

    $joined = @(); $missing = @(); $failed = @()
    foreach ($r in $Sources) {
        if (-not $entries.ContainsKey($r)) { $missing += $r; continue }
        $e = $entries[$r]
        if (-not (Test-Registry $e.Ip $RegistryPort[$r])) {
            Warn "${r}: no answer from $($e.Ip):$($RegistryPort[$r]). Wrapper not started? Different Wi-Fi? College Wi-Fi blocking laptop-to-laptop traffic? Firewall? (docs/demo-day-setup.md)"
            $failed += $r; continue
        }
        Say "attaching $r at $($e.Ip)"
        if (Connect-Registry $r $e.Ip $e.Key) { $joined += $r } else { $failed += $r }
    }

    Write-Host ''
    Get-ComposeText exec -T main python -m manage.container sources | Write-Lines
    Write-Host ''
    if ($joined.Count)  { Say "attached: $($joined -join ' ')" }
    if ($missing.Count) { Warn "no join code yet for: $($missing -join ' ')  (run 'join' again once they have started)" }
    if ($failed.Count)  { Warn "could not attach: $($failed -join ' ')  (fix, then run 'join' again)" }
    if ($missing.Count -eq 0 -and $failed.Count -eq 0) { Say 'all five registries attached' }
}

# -- console: the main laptop ----------------------------------------------------------------

function Initialize-Login {
    if (Test-Path .demo\runtime.env) { return }
    New-Item -ItemType Directory -Force .demo | Out-Null
    Say 'creating the operator login. The password is shown ONCE: note it now.'
    Invoke-Docker run --rm -v "$((Get-Location).Path)/.demo:/output" $Image configure --generate admin
    if (-not (Test-Path .demo\runtime.env)) { Die 'the login file was not created' }
}

function Invoke-Console {
    $mine = @(Get-Roles @('anpr', 'theft'))
    Assert-Docker
    [void](Get-LanIp)                     # cheap checks first: a typo should not cost a build
    $ports = @(7200) + @($mine | ForEach-Object { $RegistryPort[$_] })
    Assert-PortsFree $ports
    Initialize-Image
    if ($OpenFirewall) { Open-Firewall @($mine | ForEach-Object { $RegistryPort[$_] }) }
    Initialize-Login
    Say "starting main and $($mine -join ' ') (ANPR generates plate images on first start: allow a few minutes)"
    Invoke-ComposeMain up -d --wait main @mine
    Invoke-Join
    Write-Host ''
    Say 'console: http://127.0.0.1:7200   (user: admin)'
}

function Invoke-Status {
    Assert-Docker
    Invoke-Compose ps
    if (Test-Running 'main') { Write-Host ''; Get-ComposeText exec -T main python -m manage.container sources | Write-Lines }
}

function Invoke-Down {
    Assert-Docker
    Say "stopping project '$Project' (volumes are kept)"
    Invoke-Compose --profile '*' down
}

try {
    switch ($Command) {
        'host'    { Invoke-Host }
        'console' { Invoke-Console }
        'join'    { Assert-Docker; Invoke-Join }
        'status'  { Invoke-Status }
        'down'    { Invoke-Down }
        'help'    { Get-Help $PSCommandPath -Detailed | Out-String -Stream | Write-Lines }
        default   { Die "unknown command '$Command' (host, console, join, status, down)" }
    }
} catch {
    Write-Host "setu-demo: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
