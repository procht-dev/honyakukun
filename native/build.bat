@echo off
setlocal enabledelayedexpansion
title Building Honyakukun WASAPI Capture DLL

echo ============================================================================
echo  HONYAKUKUN WASAPI CAPTURE ENGINE - MSVC COMPILATION SCRIPT
echo ============================================================================

:: 1. Locate vswhere.exe
set "VSWHERE="
if exist "%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not defined VSWHERE if exist "%ProgramFiles%\Microsoft Visual Studio\Installer\vswhere.exe" set "VSWHERE=%ProgramFiles%\Microsoft Visual Studio\Installer\vswhere.exe"

if not defined VSWHERE (
    echo [ERROR] vswhere.exe not found!
    exit /b 1
)

:: 2. Locate Visual Studio Installation with C++ Tools
set "TEMPFILE=%TEMP%\vsinstall_%RANDOM%.txt"
"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath > "%TEMPFILE%"
set /p VSINSTALLDIR=<"%TEMPFILE%"
if exist "%TEMPFILE%" del "%TEMPFILE%"

if not defined VSINSTALLDIR (
    echo [ERROR] Could not find Visual Studio installation with x64 C++ tools.
    exit /b 1
)

:: Ensure trailing backslash for vsdevcmd compatibility
if not "%VSINSTALLDIR:~-1%"=="\" set "VSINSTALLDIR=%VSINSTALLDIR%\"
echo [INFO] Found Visual Studio at: %VSINSTALLDIR%

:: 3. Locate vcvars64.bat
set "VCVARS64=%VSINSTALLDIR%VC\Auxiliary\Build\vcvars64.bat"
if not exist "%VCVARS64%" goto :no_vcvars

echo [INFO] Initializing x64 MSVC environment...
call "%VCVARS64%" >nul
if %ERRORLEVEL% NEQ 0 goto :vcvars_failed

:: 4. Change directory to native/ source directory
cd /d "%~dp0"
echo [INFO] Current working directory: %CD%

:: 5. Compile wasapi_capture.dll
echo [INFO] Compiling wasapi_capture.dll...
cl.exe /LD /O2 /Oi /Ot /EHsc /std:c++17 /MD /W4 ^
    -DWIN32_LEAN_AND_MEAN -D_WIN32_WINNT=0x0A00 -DNTDDI_VERSION=0x0A000008 -DWASAPI_CAPTURE_EXPORTS ^
    wasapi_capture.cpp ^
    ole32.lib avrt.lib mmdevapi.lib windowsapp.lib ^
    /Fe:"wasapi_capture.dll" /Fo:"wasapi_capture.obj"

if %ERRORLEVEL% NEQ 0 goto :compile_failed

echo [SUCCESS] wasapi_capture.dll compiled successfully!

:: 6. Verify exported functions
echo.
echo [INFO] Verifying DLL Exports:
dumpbin.exe /exports wasapi_capture.dll | findstr /i "InitCaptureEngine ReadRingBuffer TerminateCaptureEngine GetCaptureAudioFormat GetActiveCaptureMode GetDroppedFramesCount"

echo ============================================================================
echo  BUILD COMPLETE
echo ============================================================================
exit /b 0

:no_vcvars
echo [ERROR] Could not find vcvars64.bat at %VCVARS64%
exit /b 1

:vcvars_failed
echo [ERROR] Failed to initialize MSVC x64 environment.
exit /b 1

:compile_failed
echo [ERROR] Compilation failed!
exit /b 1
