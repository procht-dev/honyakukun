<#
.SYNOPSIS
    Standalone Release Packager for Project Honyakukun.

.DESCRIPTION
    Assembles a complete, self-contained standalone distribution into dist/honyakukun/:
    - Publishes Release build of WPF UI (HonyakuKun.UI.exe)
    - Assembles native WASAPI capture DLL (native/wasapi_capture.dll)
    - Assembles Python daemon (honyaku_core/)
    - Copies launch scripts and generates configuration and requirements
    - Validates package integrity.
#>

[CmdletBinding()]
param(
    [string]$OutputDir = "dist/honyakukun",
    [switch]$SkipDotnetPublish
)

$ErrorActionPreference = "Stop"
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path "$ScriptRoot\..").Path
$DistPath = Join-Path $RepoRoot $OutputDir

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Project Honyakukun - Release Packager" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "Target output directory: $DistPath" -ForegroundColor Cyan

# 1. Clean & Prepare Directories
Write-Host "[1/6] Cleaning and preparing distribution directory..." -ForegroundColor Yellow
if (Test-Path $DistPath) {
    Remove-Item -Recurse -Force $DistPath
}

$dirs = @(
    "$DistPath",
    "$DistPath\ui",
    "$DistPath\native",
    "$DistPath\honyaku_core",
    "$DistPath\scripts",
    "$DistPath\config"
)
foreach ($d in $dirs) {
    if (-not (Test-Path $d)) {
        New-Item -ItemType Directory -Path $d -Force | Out-Null
    }
}
Write-Host "  [OK] Directory structure created." -ForegroundColor Green

# 2. Build and Publish WPF UI
Write-Host "[2/6] Publishing WPF UI in Release mode..." -ForegroundColor Yellow
$uiProj = "$RepoRoot\src\HonyakuKun.UI\HonyakuKun.UI.csproj"
if (-not $SkipDotnetPublish) {
    & dotnet publish $uiProj -c Release -o "$DistPath\ui" --nologo
    if ($LASTEXITCODE -ne 0) {
        Write-Error "dotnet publish failed with code $LASTEXITCODE."
        exit 1
    }
}
$uiExe = "$DistPath\ui\HonyakuKun.UI.exe"
if (-not (Test-Path $uiExe)) {
    Write-Error "Published UI executable not found: $uiExe"
    exit 1
}
Write-Host "  [OK] WPF UI published: $uiExe ($((Get-Item $uiExe).Length) bytes)" -ForegroundColor Green

# 3. Assemble Native WASAPI Capture DLL
Write-Host "[3/6] Assembling native WASAPI capture DLL..." -ForegroundColor Yellow
$srcDll = "$RepoRoot\native\wasapi_capture.dll"
if (-not (Test-Path $srcDll)) {
    # If missing, attempt compile via build.bat
    $buildBat = "$RepoRoot\native\build.bat"
    if (Test-Path $buildBat) {
        Write-Host "  DLL missing; running native/build.bat..." -ForegroundColor Yellow
        & cmd.exe /c "$buildBat"
    }
}

if (-not (Test-Path $srcDll)) {
    Write-Error "Native DLL wasapi_capture.dll not found in native/. Compilation required."
    exit 1
}

$destDll = "$DistPath\native\wasapi_capture.dll"
Copy-Item -Path $srcDll -Destination $destDll -Force
Write-Host "  [OK] Native DLL assembled: $destDll ($((Get-Item $destDll).Length) bytes)" -ForegroundColor Green

# 4. Assemble honyaku_core Python Daemon
Write-Host "[4/6] Assembling honyaku_core daemon..." -ForegroundColor Yellow
Copy-Item -Path "$RepoRoot\honyaku_core\*" -Destination "$DistPath\honyaku_core" -Recurse -Force

# Clean up pycache and compiled python artifacts in dist
Get-ChildItem -Path "$DistPath\honyaku_core" -Recurse -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path "$DistPath\honyaku_core" -Recurse -Include "*.pyc", "*.pyo" | Remove-Item -Force -ErrorAction SilentlyContinue
Write-Host "  [OK] Python backend assembled without cache artifacts." -ForegroundColor Green

# 5. Assemble Launchers, Config & Documentation
Write-Host "[5/6] Creating launchers and distribution metadata..." -ForegroundColor Yellow

# Copy launcher script
$runPs1Src = "$RepoRoot\scripts\run_honyakukun.ps1"
Copy-Item -Path $runPs1Src -Destination "$DistPath\run_honyakukun.ps1" -Force
Copy-Item -Path $runPs1Src -Destination "$DistPath\scripts\run_honyakukun.ps1" -Force

# Create run.bat convenience launcher
$runBatContent = @"
@echo off
setlocal
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0run_honyakukun.ps1" %*
"@
Set-Content -Path "$DistPath\run.bat" -Value $runBatContent -Encoding ASCII

# Create requirements.txt
$reqContent = @"
# Project Honyakukun Runtime Dependencies (Python 3.13+)
numpy>=2.0.0
scipy>=1.14.0
soxr>=0.5.0
soundfile>=0.12.1
onnxruntime>=1.20.0
faster-whisper>=1.0.0
ctranslate2>=4.5.0
llama-cpp-python>=0.3.0
"@
Set-Content -Path "$DistPath\requirements.txt" -Value $reqContent -Encoding UTF8

# Create settings.json
$settingsContent = @"
{
  "inference": {
    "tier": 1,
    "model_asr": "kotoba-tech/kotoba-whisper-v2.0-faster",
    "model_translation": "Qwen/Qwen2.5-1.5B-Instruct-GGUF"
  },
  "audio": {
    "capture_mode": 0,
    "target_pid": 0,
    "vad_onset": 0.42,
    "vad_offset": 0.30
  },
  "overlay": {
    "opacity": 1.0,
    "auto_fade_silence_sec": 4.5,
    "auto_fade_duration_ms": 400
  }
}
"@
Set-Content -Path "$DistPath\config\settings.json" -Value $settingsContent -Encoding UTF8

# Create README.md
$readmeContent = @"
# Project Honyakukun (ほんやく君) - Standalone Distribution

Windows Real-Time Japanese Audio Loopback Capture, Local Offline Neural Translation & Desktop Subtitle Overlay.

## Quick Start
1. Ensure Python 3.13+ and .NET 9.0+ are installed.
2. Install Python dependencies:
   ```cmd
   pip install -r requirements.txt
   ```
3. Run Honyakukun:
   - Double click `run.bat`, or
   - In PowerShell: `.\run_honyakukun.ps1`
   - Run in mock mode without physical audio/GPU: `.\run_honyakukun.ps1 -Mock`

## Global Hotkeys
- `Ctrl+Shift+H`: Toggle subtitle overlay visibility
- `Ctrl+Shift+O`: Toggle interactive calibration mode (drag/resize bounding box)
- `Ctrl+Shift+C`: Clear on-screen subtitles immediately
- `Ctrl+Shift+R`: Reset dialogue context history
"@
Set-Content -Path "$DistPath\README.md" -Value $readmeContent -Encoding UTF8
Write-Host "  [OK] Launchers and metadata created." -ForegroundColor Green

# 6. Package Integrity Validation
Write-Host "[6/6] Validating package integrity..." -ForegroundColor Yellow
$requiredFiles = @(
    "$DistPath\ui\HonyakuKun.UI.exe",
    "$DistPath\native\wasapi_capture.dll",
    "$DistPath\honyaku_core\main.py",
    "$DistPath\run_honyakukun.ps1",
    "$DistPath\run.bat",
    "$DistPath\requirements.txt",
    "$DistPath\config\settings.json",
    "$DistPath\README.md"
)

$allPassed = $true
foreach ($file in $requiredFiles) {
    if (-not (Test-Path $file)) {
        Write-Error "Missing required distribution file: $file"
        $allPassed = $false
    } else {
        $len = (Get-Item $file).Length
        if ($len -eq 0) {
            Write-Error "File is empty: $file"
            $allPassed = $false
        } else {
            Write-Host "  [PASS] $(Split-Path $file -Leaf) ($len bytes)" -ForegroundColor Green
        }
    }
}

if (-not $allPassed) {
    Write-Error "Distribution package integrity check FAILED."
    exit 1
}

$distItems = Get-ChildItem -Path $DistPath -Recurse
$totalSize = ($distItems | Measure-Object -Property Length -Sum).Sum
Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Distribution Package Built Successfully!" -ForegroundColor Green
Write-Host "  Location: $DistPath" -ForegroundColor Green
Write-Host "  Total Files: $($distItems.Count)" -ForegroundColor Green
Write-Host "  Total Size:  $([math]::Round($totalSize / 1MB, 2)) MB" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
