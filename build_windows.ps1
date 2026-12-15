<#
.SYNOPSIS
    Builds the Windows release of Phonemote: a standalone exe, a per-user
    installer, and optionally signed binaries.

.DESCRIPTION
    Runs PyInstaller (onefile for the portable exe, onedir for the installed
    app) and Inno Setup 6 to produce dist\phonemote.exe and
    dist\PhonemoteSetup-<version>.exe. If SIGNING_PFX and
    SIGNING_PFX_PASSWORD are set, both binaries are code-signed with
    signtool.exe (or the .NET signing API as a fallback).

    Requirements (build machine only): Python 3.12 with pip and Inno Setup 6.
#>
# Builds the Windows release: dist\phonemote.exe (standalone) and
# dist\PhonemoteSetup-<version>.exe (per-user installer).
#
# Requirements on the build machine (developers only, never for users):
#   - Python 3.12 with pip
#   - Inno Setup 6 (https://jrsoftware.org/isdl.php)
#
# Usage:  .\build_windows.ps1        (from the project folder)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# PyInstaller writes its progress to stderr. Windows PowerShell turns redirected
# stderr into error records, which would terminate the script with Stop, so the
# native calls run with Continue and are checked through $LASTEXITCODE.
function Invoke-Native {
    param([scriptblock]$Command)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Command 2>&1 | Out-Host
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
}

# Install the Python build dependencies (PyInstaller and Pillow).
Write-Host "==> Installing build tools" -ForegroundColor Cyan
if ((Invoke-Native { py -3.12 -m pip install --quiet --disable-pip-version-check pyinstaller pillow }) -ne 0) {
    throw "pip install failed"
}

# Build the standalone portable exe (PyInstaller onefile).
Write-Host "==> Building phonemote.exe (portable single file)" -ForegroundColor Cyan
if (Test-Path build) { Remove-Item build -Recurse -Force }
$code = Invoke-Native {
    py -3.12 -m PyInstaller --noconfirm --clean --onefile --windowed --name phonemote `
        --icon "assets\icon.ico" --add-data "static;static" --add-data "assets;assets" `
        --add-data "focus_helper.ps1;." --hidden-import gui server.py
}
if ($code -ne 0) { throw "PyInstaller failed ($code)" }

# Build the onedir layout that the installer packages.
Write-Host "==> Building the installed app as a folder (dist\app\phonemote)" -ForegroundColor Cyan
$code = Invoke-Native {
    py -3.12 -m PyInstaller --noconfirm --clean --onedir --windowed --name phonemote `
        --distpath "dist\app" --icon "assets\icon.ico" `
        --add-data "static;static" --add-data "assets;assets" `
        --add-data "focus_helper.ps1;." --hidden-import gui server.py
}
if ($code -ne 0) { throw "PyInstaller (onedir) failed ($code)" }

# Locate the Inno Setup 6 compiler.
$isccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)
$iscc = $isccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php and run again."
}

# Read the app version and compile the installer with Inno Setup.
Write-Host "==> Building the installer" -ForegroundColor Cyan
$version = (Select-String -Path server.py -Pattern '^VERSION = "([^"]+)"' |
    Select-Object -First 1).Matches.Groups[1].Value
if (-not $version) { throw "Could not read VERSION from server.py" }
if ((Invoke-Native { & $iscc "/DAppVersion=$version" installer.iss }) -ne 0) {
    throw "Inno Setup failed"
}

$exe = Get-Item "dist\phonemote.exe"
$setup = Get-ChildItem "dist\PhonemoteSetup-*.exe" | Sort-Object LastWriteTime |
    Select-Object -Last 1

# Optional code signing: set SIGNING_PFX (path to a .pfx) and SIGNING_PFX_PASSWORD
# before running this script to sign both binaries locally. signtool.exe (Windows
# SDK) is used when available; otherwise the .NET signing API does the same job.
if ($env:SIGNING_PFX -and $env:SIGNING_PFX_PASSWORD) {
    # Sign both binaries and verify each signature.
    Write-Host "==> Signing the binaries" -ForegroundColor Cyan
    $files = @($exe.FullName, $setup.FullName)
    $signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($signtool) {
        foreach ($file in $files) {
            & $signtool.Source sign /f $env:SIGNING_PFX /p $env:SIGNING_PFX_PASSWORD `
                /fd sha256 /tr http://timestamp.digicert.com /td sha256 $file
            if ($LASTEXITCODE -ne 0) { throw "signtool failed on $file" }
        }
    } else {
        Write-Host "  signtool.exe not found; using the .NET signing API." -ForegroundColor Yellow
        try {
            $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2(
                $env:SIGNING_PFX, $env:SIGNING_PFX_PASSWORD)
        } catch {
            throw "Could not open $($env:SIGNING_PFX): $_"
        }
        foreach ($file in $files) {
            Set-AuthenticodeSignature -FilePath $file -Certificate $cert `
                -TimestampServer "http://timestamp.digicert.com" -HashAlgorithm SHA256 `
                -ErrorAction Stop | Out-Null
        }
    }
    foreach ($file in $files) {
        $status = (Get-AuthenticodeSignature $file).Status
        Write-Host ("  {0} -> {1}" -f (Split-Path $file -Leaf), $status)
        if ($status -ne "Valid") { throw "invalid signature on $file" }
    }
}

Write-Host ""