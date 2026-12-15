<#
.SYNOPSIS
    Installs (or removes) the "Phonemote" scheduled task to start the server
    automatically when you log in to Windows.

.DESCRIPTION
    Creates a scheduled task that runs start.bat hidden at logon, so the
    server is available as soon as you sign in, without any windows.

    The task uses low privileges (it does NOT need administrator) and works
    with any regular user account. It also has restart protection: if the
    server closes unexpectedly, Windows starts it again automatically.

.PARAMETER Uninstall
    Removes the "Phonemote" scheduled task.

.PARAMETER StartNow
    Starts the task right away after installing it.

.PARAMETER Force
    Continues even if Python 3.12 is not detected (useful if Python is
    installed in a non-standard location).

.EXAMPLE
    .\install-task.ps1
    Installs the task.

.EXAMPLE
    .\install-task.ps1 -StartNow
    Installs the task and starts the server immediately.

.EXAMPLE
    .\install-task.ps1 -Uninstall
    Removes the task.

.NOTES
    To uninstall:  .\install-task.ps1 -Uninstall
    or in the Task Scheduler delete the task named "Phonemote".
#>
[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$StartNow,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

# -- Configuration ---------------------------------------------------------
$TaskName = 'Phonemote'
$TaskDescription = 'Starts the Phonemote server at logon (http://127.0.0.1:8765).'
$ScriptDir = $PSScriptRoot
$BatPath = Join-Path $ScriptDir 'start.bat'
$ServerPath = Join-Path $ScriptDir 'server.py'
$ConfigPath = Join-Path $ScriptDir 'config.json'
$CurrentUser = "$env:USERDOMAIN\$env:USERNAME"

# -- Small output helpers ---------------------------------------------------
# Print an informational message.
function Write-Info($Message) { Write-Host "  $Message" }
# Print a progress step.
function Write-Step($Message) { Write-Host "  -> $Message" }
# Print a success message in green.
function Write-Ok($Message) { Write-Host "  [OK] $Message" -ForegroundColor Green }
# Print a warning message in yellow.
function Write-Warn($Message) { Write-Host "  [!] $Message" -ForegroundColor Yellow }
# Print an error in red and exit with code 1.
function Fail($Message) {
    Write-Host ""
    Write-Host "  [ERROR] $Message" -ForegroundColor Red
    Write-Host ""
    exit 1
}

# -- Utility functions --------------------------------------------------------

# Return $true when Python 3.12 is available through the "py" launcher.
function Test-Python312 {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if (-not $py) { return $false }
    & py -3.12 -c "import sys" 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

# Return the "Phonemote" scheduled task, or $null when it does not exist.
function Get-PhonemoteTask {
    Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
}

# =====================================================================
#  UNINSTALL MODE
# =====================================================================
if ($Uninstall) {
    Write-Host ""
    Write-Host "  Phonemote - uninstall the scheduled task" -ForegroundColor Cyan
    Write-Host "  --------------------------------------"
    Write-Host ""

    $task = Get-PhonemoteTask
    if (-not $task) {
        Write-Warn "The scheduled task '$TaskName' does not exist."
        Write-Info "Nothing to remove."
        Write-Host ""
        exit 0
    }

    try {
        Write-Step "Stopping the task if it is running..."
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

        Write-Step "Removing the task..."
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Ok "Task '$TaskName' removed."
    } catch {
        Fail "Could not remove the task: $($_.Exception.Message)"
    }

    Write-Host ""
    Write-Info "The server will no longer start automatically at logon."
    Write-Info "You can still start it manually by double-clicking start.bat."
    Write-Host ""
    exit 0
}

# =====================================================================
#  INSTALL MODE
# =====================================================================
Write-Host ""
Write-Host "  Phonemote - start automatically at Windows logon" -ForegroundColor Cyan
Write-Host "  ------------------------------------------------"
Write-Host ""

# -- Requirements ------------------------------------------------------
if (-not (Test-Path $ServerPath)) {
    Fail "server.py not found in $ScriptDir. Run this script from the project folder."
}

if (-not (Test-Path $BatPath)) {
    Fail "start.bat not found in $ScriptDir. Run this script from the project folder."
}

if (-not (Test-Python312)) {
    if ($Force) {
        Write-Warn "Python 3.12 was not detected with 'py -3.12'. Continuing because of -Force."
    } else {
        Write-Host ""
        Write-Host "  [ERROR] Python 3.12 was not detected." -ForegroundColor Red
        Write-Host ""
        Write-Info "Install it from https://www.python.org/downloads/ and make sure"
        Write-Info "the Windows launcher 'py' is available. Then run this script again."
        Write-Info ""
        Write-Info "If Python is already installed but in a custom location, run:"
        Write-Info "  .\install-task.ps1 -Force"
        Write-Host ""
        exit 1
    }
}

# -- If the task already exists, remove it (idempotent) -----------------
$existing = Get-PhonemoteTask
if ($existing) {
    Write-Step "A task named '$TaskName' already exists; replacing it..."
    try {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Ok "Previous task removed."
    } catch {
        Fail "Could not remove the previous task: $($_.Exception.Message)"
    }
}

# -- Create the task ---------------------------------------------------
# Runs a PowerShell hidden that starts start.bat with --no-pause and
# waits for it (so the task tracks the server process and can stop it).
try {
    Write-Step "Creating the task for user $CurrentUser (no administrator required)..."

    $inner = "`$p = Start-Process '$BatPath' -ArgumentList '--no-pause' -WorkingDirectory '$ScriptDir' -WindowStyle Hidden -PassThru -Wait; exit `$p.ExitCode"
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -WindowStyle Hidden -Command `"$inner`""

    # Trigger: at logon of the current user.
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser

    # Low privileges, interactive session: it does NOT require admin.
    $principal = New-ScheduledTaskPrincipal -UserId $CurrentUser `
        -LogonType Interactive -RunLevel Limited

    # Resilient settings: works on battery, restarts if it fails,
    # no execution time limit, hidden window.
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew
    $settings.Hidden = $true

    Register-ScheduledTask -TaskName $TaskName `
        -Action $action `
        -Trigger $trigger `
        -Principal $principal `
        -Settings $settings `
        -Description $TaskDescription | Out-Null

    Write-Ok "Task '$TaskName' registered."
} catch {
    Fail "Could not register the task: $($_.Exception.Message)"
}

# -- Verify it was created ---------------------------------------------
$created = Get-PhonemoteTask
if (-not $created) {
    Fail "The task was not created. Check the Task Scheduler."
}
Write-Ok "Task ready (state: $($created.State))."

# -- Optionally start it now -------------------------------------------
if ($StartNow) {
    Write-Step "Starting the server now..."
    try {
        Start-ScheduledTask -TaskName $TaskName
        Write-Ok "Task started."
    } catch {
        Write-Warn "Could not start the task: $($_.Exception.Message)"
    }
}

# -- Final summary -----------------------------------------------------
Write-Host ""
Write-Host "  Installation complete." -ForegroundColor Green
Write-Host "  ----------------------------------------------------"
Write-Info "The server will start automatically every time you log in"
Write-Info "to Windows (task '$TaskName', runs $BatPath hidden)."
Write-Info ""
Write-Info "To start it now without logging in again:"
Write-Info "  .\install-task.ps1 -StartNow"
Write-Info ""
Write-Info "To remove the task:"
Write-Info "  .\install-task.ps1 -Uninstall"
Write-Info ""
Write-Info "Test it from this PC:  http://127.0.0.1:8765"

# Try to show the real address (token included) if config.json exists.
if (Test-Path $ConfigPath) {
    try {
        $cfg = Get-Content $ConfigPath -Raw | ConvertFrom-Json
        $port = if ($cfg.port) { $cfg.port } else { 8765 }
        $ip = (Get-NetIPConfiguration |
            Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } |
            Select-Object -First 1).IPv4Address.IPAddress
        if ($ip) {
            Write-Info "From your phone:       http://${ip}:${port}/?t=$($cfg.token)"
        }
    } catch {
        Write-Warn "Could not read config.json to show the phone URL."
    }
}

Write-Host ""
Write-Info "If the phone does not connect, check the Windows firewall"
Write-Info "(allow Python on the private network)."
Write-Host ""
Write-Info "Remember: the phone must be on the same Wi-Fi network as this PC."
Write-Host ""
exit 0
