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

Write-Host "==> Installing build tools" -ForegroundColor Cyan
if ((Invoke-Native { py -3.12 -m pip install --quiet --disable-pip-version-check pyinstaller pillow }) -ne 0) {
    throw "pip install failed"
}

Write-Host "==> Building phonemote.exe" -ForegroundColor Cyan
if (Test-Path build) { Remove-Item build -Recurse -Force }
$code = Invoke-Native {
    py -3.12 -m PyInstaller --noconfirm --clean --onefile --name phonemote `
        --add-data "static;static" server.py
}
if ($code -ne 0) { throw "PyInstaller failed ($code)" }

$isccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)
$iscc = $isccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php and run again."
}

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
Write-Host ""
Write-Host "Done:" -ForegroundColor Green
Write-Host ("  {0}  ({1:N1} MB)" -f $exe.FullName, ($exe.Length / 1MB))
Write-Host ("  {0}  ({1:N1} MB)" -f $setup.FullName, ($setup.Length / 1MB))
