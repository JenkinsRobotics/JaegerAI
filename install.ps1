<#
.SYNOPSIS
    JaegerAI One-Command Windows Installer (PowerShell).
.EXAMPLE
    .\install.ps1 -Profile full
    .\install.ps1 -Profile core -SkipUi
#>
[CmdletBinding()]
param(
    [ValidateSet("core", "business", "companion", "droid", "full")]
    [string]$Profile = "full",
    [string]$Venv = "",
    [switch]$SkipUi,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$RepoRoot = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$SetupPy = Join-Path $RepoRoot "scripts\setup.py"

if (-not (Test-Path $SetupPy)) {
    $Target = if ($env:JAEGER_INSTALL_ROOT) { $env:JAEGER_INSTALL_ROOT } else { Join-Path $HOME "JaegerAI" }
    $RepoUrl = if ($env:JAEGER_REPO_URL) { $env:JAEGER_REPO_URL } else { "https://github.com/JenkinsRobotics/JaegerAI.git" }
    Write-Host "[jaeger-install] Cloning JaegerAI into $Target..."
    git clone $RepoUrl $Target
    $SetupPy = Join-Path $Target "scripts\setup.py"
}

$Python = $null
foreach ($cand in @("py", "python", "python3")) {
    $cmd = Get-Command $cand -ErrorAction SilentlyContinue
    if ($cmd) {
        $Python = $cmd.Source
        break
    }
}
if (-not $Python) {
    throw "Python 3.11+ was not found on PATH. Install Python 3.11 or 3.12 from https://www.python.org/downloads/."
}

$PyArgs = @()
if ((Split-Path $Python -Leaf) -ieq "py.exe") {
    $PyArgs += "-3"
}
$PyArgs += @("-B", $SetupPy, "--profile", $Profile)
if ($Venv) { $PyArgs += @("--venv", $Venv) }
if ($SkipUi) { $PyArgs += "--skip-ui" }
if ($DryRun) { $PyArgs += "--dry-run" }

& $Python @PyArgs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
