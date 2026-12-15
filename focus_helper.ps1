<#
.SYNOPSIS
    Long-lived Windows UI Automation helper that reads the focused text
    field and writes text back to it, for Phonemote.

.DESCRIPTION
    Phonemote starts this helper once and talks to it over stdin/stdout with
    one JSON request per line. It reads the focused control's text, caret
    position and placeholder via System.Windows.Automation (TextPattern and
    ValuePattern) and writes text back through ValuePattern.SetValue, moving
    the caret afterwards with SendKeys.

    Commands (one JSON object per line):
      {"cmd":"focused"}                          -> report the focused field
      {"cmd":"set_edit","text":str,"caret":int}  -> write text and move caret
      {"cmd":"ping"}                             -> {"ok":true}
      {"cmd":"quit"}                             -> exit

.PARAMETER Command
    The JSON "cmd" field: "focused", "set_edit", "ping" or "quit".

.PARAMETER Text
    The JSON "text" field for "set_edit": the value written to the field.

.PARAMETER Caret
    The JSON "caret" field for "set_edit": the caret offset after writing.

.EXAMPLE
    {"cmd":"focused"}

.EXAMPLE
    {"cmd":"set_edit","text":"hello","caret":5}
#>
# focus_helper.ps1 — long-lived Windows UI Automation reader for Phonemote.
#
# Phonemote starts this helper once and talks to it with one JSON line per
# request on stdin/stdout.  Keeping it alive matters: the first UIA call of a
# fresh PowerShell process takes ~700 ms (and the first call into a Chromium
# window can take ~1 s), later calls take ~10 ms.
#
# Commands:
#   {"cmd":"focused"} -> one line: {"editable":bool,"password":bool,"control":str,
#                                   "text":str,"caret":int,"truncated":bool,
#                                   "placeholder":str,"can_set_value":bool}
#   {"cmd":"set_edit","text":str,"caret":int}
#                     -> {"ok":true} or {"error":str}
#   {"cmd":"ping"}    -> {"ok":true}
#   {"cmd":"quit"}    -> process exits
#
# Notes:
#   * Password fields are reported but their text is never read.
#   * ValuePattern.Value is the real content of the field, so it is preferred
#     when it exists: TextPattern can expose the placeholder of an empty
#     Chromium field as if it were text.  When the value pattern exists and is
#     empty but TextPattern returns something, that something is the
#     placeholder: it is reported separately and never mixed with the text.
#     Read-only value patterns mean "not editable".
#   * `set_edit` writes the whole value through ValuePattern.SetValue (which
#     keeps the phone and the PC in sync even when the user edits in the middle
#     of the text) and then puts the caret with keyboard navigation ({CTRL}+{HOME}
#     and {RIGHT}).  It answers {"error":"not_writable"} when the focused control
#     cannot be written that way and {"error":"not_focused"} when it lost the
#     keyboard focus, so the phone can fall back to keystrokes.
#   * The caret offset comes from the collapsed selection measured from the
#     document start.  TextPatternRangeEndpoint cannot be resolved by Windows
#     PowerShell, so the numeric enum values are used (0 = Start, 1 = End and
#     0 = TextUnit.Character).

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms

$maxChars = 4000
$ENDPOINT_START = 0
$ENDPOINT_END = 1

# Escape non-ASCII characters and write one JSON reply line to stdout.
function Write-Reply([string]$json) {
    # Keep the pipe pure ASCII: every non-ASCII character becomes \uXXXX so the
    # console code page can never mangle accented or CJK text.
    $escaped = [System.Text.StringBuilder]::new($json.Length + 16)
    foreach ($ch in $json.ToCharArray()) {
        $code = [int]$ch
        if ($code -le 126) {
            [void]$escaped.Append($ch)
        } else {
            [void]$escaped.AppendFormat('\u{0:x4}', $code)
        }
    }
    [Console]::Out.WriteLine($escaped.ToString())
    [Console]::Out.Flush()
}

# Read the focused control and return its text, caret and placeholder.
function Get-FocusReply() {
    $result = @{
        editable      = $false
        password      = $false
        control       = ''
        text          = ''
        caret         = 0
        truncated     = $false
        placeholder   = ''
        can_set_value = $false
    }
    $ae = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ($null -eq $ae) { return $result }
    try {
        $result.control = $ae.Current.ControlType.ProgrammaticName
        $result.password = [bool]$ae.Current.IsPassword
    } catch {
        return $result
    }
    if ($result.password) { return $result }
    if ($result.control -ne 'ControlType.Edit' -and $result.control -ne 'ControlType.Document') {
        return $result
    }

    $tp = $null
    $vp = $null
    $tpText = ''
    $tpOk = $false
    $caret = 0
    $truncated = $false
    $valueText = $null
    $hasValue = $false

    if ($ae.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
        try {
            $doc = $tp.DocumentRange
            $tpText = $doc.GetText($maxChars + 1)
            $tpOk = $true
            $selection = $tp.GetSelection()
            if ($selection -and $selection.Count -gt 0) {
                $before = $doc.Clone()
                $before.MoveEndpointByRange($ENDPOINT_END, $selection[0], $ENDPOINT_START)
                $caret = [Math]::Min($before.GetText(-1).Length, $maxChars)
            }
        } catch {
            $tpOk = $false
        }
    }

    if ($ae.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
        try {
            if ($vp.Current.IsReadOnly) { return $result }
            $valueText = [string]$vp.Current.Value
            $hasValue = $true
            $result.can_set_value = $true
        } catch {
            $hasValue = $false
            $valueText = $null
        }
    }

    if (-not $hasValue -and -not $tpOk) {
        return $result
    }
    $text = if ($hasValue) { $valueText } else { $tpText }
    if ($text.Length -gt $maxChars) {
        $text = $text.Substring(0, $maxChars)
        $truncated = $true
    }
    # An empty Chromium field exposes its placeholder through TextPattern even
    # though the value is empty: report it as a hint, never as the content.
    if ($hasValue -and $text -eq '' -and $tpOk) {
        $hint = ($tpText -replace "`r", '').Trim()
        if ($hint.Length -gt 200) { $hint = $hint.Substring(0, 200) }
        $result.placeholder = $hint
    }
    $result.editable = $true
    $result.text = $text
    $result.caret = $caret
    $result.truncated = $truncated
    return $result
}

# Write the whole field value via ValuePattern and move the caret with SendKeys.
function Invoke-SetEdit($text, $caretValue) {
    if ($null -eq $text -or $text -isnot [string]) {
        return @{ error = 'missing text' }
    }
    if ($text.Length -gt $maxChars) { $text = $text.Substring(0, $maxChars) }
    $ae = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ($null -eq $ae) { return @{ error = 'not_writable' } }
    try {
        $control = $ae.Current.ControlType.ProgrammaticName
        if ([bool]$ae.Current.IsPassword) { return @{ error = 'not_writable' } }
    } catch {
        return @{ error = 'not_writable' }
    }
    if ($control -ne 'ControlType.Edit' -and $control -ne 'ControlType.Document') {
        return @{ error = 'not_writable' }
    }
    $vp = $null
    if (-not $ae.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
        return @{ error = 'not_writable' }
    }
    try {
        if ($vp.Current.IsReadOnly) { return @{ error = 'not_writable' } }
        $vp.SetValue($text)
    } catch {
        return @{ error = 'not_writable' }
    }
    # Put the caret where the phone said.  UIA's TextPatternRange has no
    # Collapse method, so a range cannot be turned into a caret; instead the
    # control already has the keyboard focus after the click, so go to the
    # start of the document and step right the requested number of times.
    $caretIndex = 0
    if ($null -ne $caretValue -and "$caretValue" -ne '') {
        $caretIndex = [int]$caretValue
    }
    if ($caretIndex -lt 0) { $caretIndex = 0 }
    if ($caretIndex -gt $text.Length) { $caretIndex = $text.Length }
    if (-not [bool]$ae.Current.HasKeyboardFocus) {
        return @{ error = 'not_focused'; ok = $false }
    }
    [System.Windows.Forms.SendKeys]::SendWait('^{HOME}')
    $remaining = $caretIndex
    while ($remaining -gt 0) {
        $step = [Math]::Min($remaining, 200)
        [System.Windows.Forms.SendKeys]::SendWait('{RIGHT}' * $step)
        $remaining -= $step
    }
    return @{ ok = $true }
}

Write-Reply '{"ready":true}'
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if ($line.Trim() -eq '') { continue }
    try {
        $cmd = $line | ConvertFrom-Json
        switch ($cmd.cmd) {
            'focused' {
                Write-Reply ((Get-FocusReply) | ConvertTo-Json -Compress -Depth 3)
            }
            'set_edit' {
                Write-Reply ((Invoke-SetEdit $cmd.text $cmd.caret) | ConvertTo-Json -Compress)
            }
            'ping' {
                Write-Reply '{"ok":true}'
            }
            'quit' {
                break
            }
            default {
                Write-Reply '{"error":"unknown command"}'
            }
        }
        if ($cmd.cmd -eq 'quit') { break }
    } catch {
        Write-Reply (@{ error = $_.Exception.Message } | ConvertTo-Json -Compress)
    }
}
