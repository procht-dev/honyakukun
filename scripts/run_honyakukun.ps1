<#
.SYNOPSIS
    Coordinated Launcher for Project Honyakukun (honyaku-core daemon + honyaku-ui WPF overlay).

.DESCRIPTION
    Verifies Python 3.13+ and .NET 9.0+ runtime environments.
    Launches the background honyaku-core daemon, waits for Named Pipe availability handshake,
    launches the WPF desktop overlay, and monitors execution with clean teardown on exit.
#>

[CmdletBinding()]
param(
    [switch]$Mock,
    [ValidateSet(1, 2)]
    [int]$Tier = 1,
    [ValidateSet(0, 1)]
    [int]$Mode = 0,
    [Alias('Pid')]
    [int]$TargetPid = 0,
    [switch]$HeadlessUI,
    [switch]$DebugMode,
    [string]$PipeEvents = "\\.\pipe\honyakukun_events",
    [string]$PipeControl = "\\.\pipe\honyakukun_control",
    [int]$PipeTimeoutSeconds = 15
)

$ErrorActionPreference = "Stop"
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (Test-Path "$ScriptRoot\honyaku_core") {
    $RepoRoot = (Resolve-Path "$ScriptRoot").Path
} else {
    $RepoRoot = (Resolve-Path "$ScriptRoot\..").Path
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Project Honyakukun (ほんやく君) - System Launcher" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Environment Verification
Write-Host "[1/4] Verifying execution environment..." -ForegroundColor Yellow

# Verify Python 3.13+
$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    Write-Error "Python executable not found in PATH. Please install Python 3.13+."
    exit 1
}

$pyVerStr = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
$pyParts = $pyVerStr.Trim().Split('.')
$pyMajor = [int]$pyParts[0]
$pyMinor = [int]$pyParts[1]
if ($pyMajor -lt 3 -or ($pyMajor -eq 3 -and $pyMinor -lt 13)) {
    Write-Error "Python 3.13+ required. Detected Python $pyVerStr."
    exit 1
}
Write-Host "  [OK] Python version: $pyVerStr" -ForegroundColor Green

# Verify dotnet runtime 9.0+
$dotnetCmd = Get-Command dotnet -ErrorAction SilentlyContinue
if (-not $dotnetCmd) {
    Write-Error ".NET SDK/Runtime not found in PATH. Please install .NET 9.0+."
    exit 1
}

$runtimes = & dotnet --list-runtimes
$hasNet9 = $runtimes | Where-Object { $_ -match "Microsoft\.(WindowsDesktop|NETCore)\.App 9\." }
if (-not $hasNet9) {
    Write-Warning ".NET 9 runtime not explicitly found in list-runtimes. Proceeding with installed dotnet..."
} else {
    Write-Host "  [OK] .NET 9 runtime detected." -ForegroundColor Green
}

# 2. Launch Background Core Daemon
Write-Host "[2/4] Starting honyaku-core background daemon..." -ForegroundColor Yellow
$coreArgs = @("-m", "honyaku_core.main", "--tier", "$Tier", "--mode", "$Mode")
if ($Mock) { $coreArgs += "--mock" }
if ($TargetPid -gt 0) { $coreArgs += @("--pid", "$TargetPid") }
if ($DebugMode) { $coreArgs += "--debug" }
if ($PipeEvents -ne "\\.\pipe\honyakukun_events") { $coreArgs += @("--events-pipe", "$PipeEvents") }
if ($PipeControl -ne "\\.\pipe\honyakukun_control") { $coreArgs += @("--control-pipe", "$PipeControl") }

$coreStartInfo = New-Object System.Diagnostics.ProcessStartInfo
$coreStartInfo.FileName = "python"
$coreStartInfo.Arguments = ($coreArgs -join " ")
$coreStartInfo.WorkingDirectory = "$RepoRoot"
$coreStartInfo.UseShellExecute = $false
$coreStartInfo.CreateNoWindow = $true

$coreProc = [System.Diagnostics.Process]::Start($coreStartInfo)
if (-not $coreProc) {
    Write-Error "Failed to launch Python daemon."
    exit 1
}
Write-Host "  [OK] Daemon process started (PID: $($coreProc.Id))" -ForegroundColor Green

# 3. Named Pipe Handshake Wait Loop
Write-Host "[3/4] Waiting for Named Pipe handshake ($PipeEvents)..." -ForegroundColor Yellow
$handshakeDeadline = [DateTime]::UtcNow.AddSeconds($PipeTimeoutSeconds)
$pipeReady = $false

while ([DateTime]::UtcNow -lt $handshakeDeadline) {
    if ($coreProc.HasExited) {
        Write-Error "Daemon process exited unexpectedly with code $($coreProc.ExitCode) during handshake."
        exit 1
    }

    try {
        $pipeFiles = [System.IO.Directory]::GetFiles("\\.\pipe\")
        if ($pipeFiles -contains $PipeEvents) {
            $pipeReady = $true
            break
        }
    } catch {
        # Directory enumeration can briefly fail on busy pipes
    }

    Start-Sleep -Milliseconds 250
}

if (-not $pipeReady) {
    Write-Error "Timed out waiting for Named Pipe $PipeEvents after $PipeTimeoutSeconds seconds."
    try { Stop-Process -Id $coreProc.Id -Force -ErrorAction SilentlyContinue } catch {}
    exit 1
}
Write-Host "  [OK] Named Pipe handshake established." -ForegroundColor Green

# 4. Launch Desktop UI or Headless Mode
$uiProc = $null
try {
    if ($HeadlessUI) {
        Write-Host "[4/4] Headless UI mode requested; skipping WPF overlay launch." -ForegroundColor Yellow
        Write-Host "Honyakukun daemon is running. Press Ctrl+C to terminate." -ForegroundColor Cyan
        while (-not $coreProc.HasExited) {
            Start-Sleep -Milliseconds 500
        }
    } else {
        Write-Host "[4/4] Launching HonyakuKun WPF Desktop Overlay..." -ForegroundColor Yellow
        $uiExe = "$RepoRoot\dist\honyakukun\ui\HonyakuKun.UI.exe"
        if (-not (Test-Path $uiExe)) {
            $uiExe = "$RepoRoot\ui\HonyakuKun.UI.exe"
        }
        if (-not (Test-Path $uiExe)) {
            $uiExe = "$RepoRoot\src\HonyakuKun.UI\bin\Release\net9.0-windows\HonyakuKun.UI.exe"
        }
        if (-not (Test-Path $uiExe)) {
            $uiExe = "$RepoRoot\src\HonyakuKun.UI\bin\Debug\net9.0-windows\HonyakuKun.UI.exe"
        }

        if (Test-Path $uiExe) {
            $uiProc = Start-Process -FilePath $uiExe -WorkingDirectory "$RepoRoot" -PassThru
            Write-Host "  [OK] WPF UI started from binary (PID: $($uiProc.Id))" -ForegroundColor Green
        } else {
            Write-Host "  Binary not found, launching UI via 'dotnet run'..." -ForegroundColor Yellow
            $uiProc = Start-Process -FilePath "dotnet" -ArgumentList @("run", "--project", "$RepoRoot\src\HonyakuKun.UI\HonyakuKun.UI.csproj", "-c", "Release", "--no-build") -WorkingDirectory "$RepoRoot" -PassThru
            Write-Host "  [OK] WPF UI started via dotnet run (PID: $($uiProc.Id))" -ForegroundColor Green
        }

        # Monitor processes
        while (-not $uiProc.HasExited -and -not $coreProc.HasExited) {
            Start-Sleep -Milliseconds 500
        }
    }
} finally {
    Write-Host "`nStopping Honyakukun processes..." -ForegroundColor Yellow
    if ($uiProc -and -not $uiProc.HasExited) {
        try { Stop-Process -Id $uiProc.Id -Force -ErrorAction SilentlyContinue } catch {}
    }
    if ($coreProc -and -not $coreProc.HasExited) {
        try { Stop-Process -Id $coreProc.Id -Force -ErrorAction SilentlyContinue } catch {}
    }
    Write-Host "All processes stopped cleanly." -ForegroundColor Green
}
