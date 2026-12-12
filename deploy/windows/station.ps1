param(
  [Parameter(Mandatory=$true,Position=0)]
  [ValidateSet('Bootstrap','Run','Local','Gateway','GateCheck','Tunnel','Public','Listeners')]
  [string]$Action,
  [string]$PublicUrl
)
$ErrorActionPreference = 'Stop'
$base = if ($env:QR_DEMO_BASE) { $env:QR_DEMO_BASE } else { Join-Path $env:LOCALAPPDATA 'QUISHINGDetect\windows-demo' }
$base = (Resolve-Path -LiteralPath $base).Path
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$python = Join-Path $base 'venv\Scripts\python.exe'
$check = Join-Path $PSScriptRoot 'check.py'
$config = Join-Path $PSScriptRoot 'Caddyfile'
if (-not (Test-Path -LiteralPath (Join-Path $base 'state\install.json') -PathType Leaf)) {throw 'Install gate missing'}
$install = Get-Content -Raw -LiteralPath (Join-Path $base 'state\install.json') | ConvertFrom-Json
if ($install.status -cne 'LOCAL_INSTALL_PASS' -or $install.repo -ine $repo) {throw 'This installation belongs to a different checkout'}
$env:QUISHING_MODE = 'static_risk'
$env:QUISHING_MODEL_DIR = Join-Path $base 'state\private-model'
$env:QUISHING_DB_PATH = Join-Path $base 'state\scanner.sqlite3'
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONPATH = $null
if (-not $env:QR_API_PORT) {$env:QR_API_PORT='8000'}
if (-not $env:QR_DESKTOP_PORT) {$env:QR_DESKTOP_PORT='8501'}
if (-not $env:QR_MOBILE_PORT) {$env:QR_MOBILE_PORT='8028'}
if (-not $env:QR_GATE_PORT) {$env:QR_GATE_PORT='8787'}
$ports = @($env:QR_API_PORT,$env:QR_DESKTOP_PORT,$env:QR_MOBILE_PORT,$env:QR_GATE_PORT)
foreach ($p in $ports) { if ($p -notmatch '^[1-9][0-9]{3,4}$' -or [int]$p -gt 65535 -or [int]$p -lt 1024) {throw 'Invalid demo port'} }
if (@($ports | Select-Object -Unique).Length -ne 4) {throw 'Each service needs its own port'}
function Check-Exit { if ($LASTEXITCODE -ne 0) {throw "Previous command failed: $LASTEXITCODE"} }
function Get-DemoListeners {
  @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $ports -contains [string]$_.LocalPort })
}
function Confirm-Gateway {
  $s = @(Get-DemoListeners)
  if ($s.Count -ne 4 -or @($s | Where-Object LocalAddress -ne '127.0.0.1').Count) {throw 'Expected exactly four loopback demo listeners'}
  $g = @($s | Where-Object LocalPort -eq ([int]$env:QR_GATE_PORT))
  if ($g.Count -ne 1) {throw 'Gateway listener missing'}
  $proc = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $g[0].OwningProcess)
  if ($proc.Name -ine 'caddy.exe' -or -not $proc.CommandLine -or
      $proc.CommandLine.IndexOf($config,[StringComparison]::OrdinalIgnoreCase) -lt 0) {throw 'Listener is not the Caddy instance for this checkout'}
  & $python -I -B $check gateway
  Check-Exit
}
Push-Location -LiteralPath $repo
try {
  $sha = git rev-parse HEAD
  Check-Exit
  $dirty = git status --porcelain --untracked-files=all
  Check-Exit
  if ($sha -cne $install.commit -or $dirty) {throw 'Wrong checkout or local edits'}
  switch ($Action) {
    Bootstrap {
      if (Test-Path -LiteralPath $env:QUISHING_DB_PATH) {throw 'DB exists: do not bootstrap again or replace the DB'}
      & $python scripts/manage.py bootstrap qr-admin
      Check-Exit
    }
    Run {
      if (-not (Test-Path -LiteralPath $env:QUISHING_DB_PATH -PathType Leaf)) {throw 'Bootstrap the local admin first'}
      & $python scripts/manage.py run --profile full --api-port $env:QR_API_PORT --desktop-port $env:QR_DESKTOP_PORT --mobile-port $env:QR_MOBILE_PORT
      Check-Exit
    }
    Local { & $python -I -B $check local; Check-Exit }
    Gateway {
      if (@(Get-DemoListeners | Where-Object LocalPort -eq ([int]$env:QR_GATE_PORT)).Count) {throw 'Gateway port busy'}
      try {
        $env:QR_DEMO_HASH = & $python -I -B $check new-hash
        Check-Exit
        if ($env:QR_DEMO_HASH -notmatch '^\$2[aby]\$12\$[./A-Za-z0-9]{53}$') {throw 'Missing gateway hash'}
        & caddy validate --config $config --adapter caddyfile
        Check-Exit
        & caddy run --config $config --adapter caddyfile
        Check-Exit
      } finally { $env:QR_DEMO_HASH = $null }
    }
    GateCheck { Confirm-Gateway }
    Tunnel {
      foreach ($n in 'config.yml','config.yaml') {
        if (Test-Path -LiteralPath (Join-Path $env:USERPROFILE ".cloudflared\$n")) {throw 'Existing tunnel config: use a separate clean Windows account; leave that config intact'}
      }
      if (@(Get-ChildItem Env: | Where-Object Name -like 'TUNNEL_*').Count) {throw 'Use a clean terminal/account without inherited cloudflared settings'}
      Confirm-Gateway
      Write-Host 'Starting a temporary HTTPS demo; keep this terminal open; Ctrl+C here first to end public access.'
      & cloudflared tunnel --no-autoupdate --url ("http://127.0.0.1:" + $env:QR_GATE_PORT)
      Check-Exit
    }
    Public { if (-not $PublicUrl) {throw 'Pass -PublicUrl with the exact HTTPS URL from this session'}; & $python -I -B $check public $PublicUrl; Check-Exit }
    Listeners { Get-DemoListeners | Select-Object LocalAddress,LocalPort,OwningProcess }
  }
} finally { Pop-Location }
