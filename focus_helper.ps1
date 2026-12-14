# focus_helper.ps1 — long-lived Windows UI Automation reader for Phonemote.
#
# Phonemote starts this helper once and talks to it with one JSON line per
# request on stdin/stdout.  Keeping it alive matters: the first UIA call of a
# fresh PowerShell process takes ~700 ms (and the first call into a Chromium
# window can take ~1 s), later calls take ~10 ms.
#
# Commands:
#   {"cmd":"focused"} -> one line: {"editable":bool,"password":bool,"control":str,
#                                   "text":str,"caret":int,"truncated":bool}
#   {"cmd":"ping"}    -> {"ok":true}
#   {"cmd":"quit"}    -> process exits
#
# Notes:
#   * Password fields are reported but their text is never read.
#   * TextPattern is preferred (it is the real content; ValuePattern can expose
#     the placeholder of an empty Chromium field).  ValuePattern is only the
#     fallback, and a read-only value pattern means "not editable".
#   * The caret offset comes from the collapsed selection measured from the
#     document start.  TextPatternRangeEndpoint cannot be resolved by Windows
#     PowerShell, so the numeric enum values are used (0 = Start, 1 = End).

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes

$maxChars = 4000
$ENDPOINT_START = 0
$ENDPOINT_END = 1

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

function Get-FocusReply() {
    $result = @{
        editable  = $false
        password  = $false
        control   = ''
        text      = ''
        caret     = 0
        truncated = $false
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
    $text = ''
    $caret = 0
    $truncated = $false
    $editable = $false

    if ($ae.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
        try {
            $doc = $tp.DocumentRange
            $text = $doc.GetText($maxChars + 1)
            if ($text.Length -gt $maxChars) {
                $text = $text.Substring(0, $maxChars)
                $truncated = $true
            }
            $editable = $true
            $selection = $tp.GetSelection()
            if ($selection -and $selection.Count -gt 0) {
                $before = $doc.Clone()
                $before.MoveEndpointByRange($ENDPOINT_END, $selection[0], $ENDPOINT_START)
                $caret = [Math]::Min($before.GetText(-1).Length, $maxChars)
            }
        } catch {
            $editable = $false
        }
    }

    if ($ae.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) {
        try {
            if ($vp.Current.IsReadOnly) { return $result }
            $editable = $true
            if (-not $tp) {
                $text = $vp.Current.Value
                if ($text.Length -gt $maxChars) {
                    $text = $text.Substring(0, $maxChars)
                    $truncated = $true
                }
            }
        } catch {
            # keep whatever TextPattern gave us
        }
    }

    $result.editable = $editable
    if ($editable) {
        $result.text = $text
        $result.caret = $caret
        $result.truncated = $truncated
    }
    return $result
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
