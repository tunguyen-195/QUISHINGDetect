#Requires -Version 5.1
[CmdletBinding()]
param([switch]$LocalOnly)
$ErrorActionPreference = 'Stop'

function Refresh-Path {
    $env:Path = (@($env:Path, [Environment]::GetEnvironmentVariable('Path','User'),
        [Environment]::GetEnvironmentVariable('Path','Machine')) -join ';')
}
function Find-Python311 {
    $ErrorActionPreference = 'Continue' # A launcher can exist before 3.11 is installed.
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $result = & $launcher.Source -3.11 -I -c "import sys, struct; assert struct.calcsize('P')==8; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $result) { return $result }
    }
    foreach ($candidate in @((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'),
                              (Join-Path $env:ProgramFiles 'Python311\python.exe'),
                              (Get-Command python.exe -ErrorAction SilentlyContinue).Source)) {
        if ($candidate -and $candidate -notlike '*\Microsoft\WindowsApps\python.exe' -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            & $candidate -I -c "import sys, struct; sys.exit(sys.version_info[:2]!=(3,11) or struct.calcsize('P')!=8)"
            if ($LASTEXITCODE -eq 0) { return $candidate }
        }
    }
}
function Install-Tool([string]$Id) {
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {throw "Install Microsoft App Installer (WinGet), or install $Id from its official publisher, then rerun."}
    Write-Host "Installing $Id from WinGet..."
    & winget.exe install --exact --id $Id --source winget --architecture x64 --accept-source-agreements --accept-package-agreements
    $code = $LASTEXITCODE
    Refresh-Path
    if ($code -ne 0) {throw "WinGet returned $code for $Id. Check its output; rerun in a new terminal if a restart is required."}
}

Push-Location -LiteralPath $PSScriptRoot
try {
    if ([Console]::IsInputRedirected) {throw 'Use an interactive Windows Terminal for the two passwords.'}
    if (-not [Environment]::Is64BitOperatingSystem) {throw 'Windows x64 is required.'}
    $base = if ($env:QR_DEMO_BASE) { $env:QR_DEMO_BASE } else { Join-Path $env:LOCALAPPDATA 'QUISHINGDetect\windows-demo' }
    if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) { Install-Tool 'Git.Git' }
    $python = Find-Python311
    if (-not $python) { Install-Tool 'Python.Python.3.11'; $python = Find-Python311 }
    if (-not $python) {throw 'CPython 3.11 x64 was not found; reopen Windows Terminal and retry.'}
    foreach ($tool in @(@('caddy.exe','CaddyServer.Caddy'), @('cloudflared.exe','Cloudflare.cloudflared'))) {
        if (-not (Get-Command $tool[0] -ErrorAction SilentlyContinue)) { Install-Tool $tool[1] }
        if (-not (Get-Command $tool[0] -ErrorAction SilentlyContinue)) {throw "Cannot find $($tool[0]) on PATH; reopen the terminal or follow deploy/windows/README.md."}
    }
    if (-not (Test-Path -LiteralPath (Join-Path $base 'state\install.json') -PathType Leaf)) {
        & $python -I -B deploy/windows/install.py
        if ($LASTEXITCODE -ne 0) {throw 'Installation did not complete. See the first error above.'}
    }
    $runtime = Join-Path $base 'venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $runtime -PathType Leaf)) {throw 'The installed venv is missing. Preserve the DB and choose a fresh QR_DEMO_BASE.'}
    $options = @()
    if ($LocalOnly) { $options += '--local-only' }
    & $runtime -I -B -u deploy/windows/session.py @options
    $exitCode = $LASTEXITCODE
} finally { Pop-Location }
exit $exitCode
