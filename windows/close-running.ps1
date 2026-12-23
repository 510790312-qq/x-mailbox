# Close a running X-Mailbox instance from the install directory so the
# installer/uninstaller can overwrite its files (a running pythonw.exe
# locks python\*.pyd, which used to surface as a raw NSIS
# "cannot open file for writing" dialog on every upgrade).
#
# Only processes whose executable lives under -InstDir are touched;
# unrelated python.exe/pythonw.exe processes are never killed.
# Exit code 0 = nothing from InstDir is running anymore, 1 = still running.
# ASCII only: Windows PowerShell 5.1 misreads BOM-less UTF-8 scripts.
param([Parameter(Mandatory = $true)][string]$InstDir)

$ErrorActionPreference = 'SilentlyContinue'
$root = $InstDir.TrimEnd('\')

function Get-XMailboxProcesses {
    Get-CimInstance Win32_Process | Where-Object {
        $_.ExecutablePath -and
        $_.ExecutablePath.StartsWith($root + '\',
            [System.StringComparison]::OrdinalIgnoreCase)
    }
}

if (@(Get-XMailboxProcesses).Count -eq 0) { exit 0 }

# Graceful first: ask the app itself to exit (same endpoint as the
# page's exit button; needs the local CSRF token from check-auth).
try {
    $auth = Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/check-auth' `
        -TimeoutSec 2
    if ($auth.csrfToken -and $auth.authDisabled) {
        Invoke-RestMethod -Uri 'http://127.0.0.1:5000/api/shutdown' `
            -Method Post -TimeoutSec 2 -ContentType 'application/json' `
            -Body '{}' -Headers @{
                Origin         = 'http://127.0.0.1:5000'
                'X-CSRF-Token' = $auth.csrfToken
            } | Out-Null
    }
} catch {
}

# Give the graceful exit a moment, then force-stop only the processes
# running from the install directory.
for ($i = 0; $i -lt 15; $i++) {
    if (@(Get-XMailboxProcesses).Count -eq 0) {
        Start-Sleep -Milliseconds 300
        exit 0
    }
    Start-Sleep -Milliseconds 200
}
foreach ($proc in @(Get-XMailboxProcesses)) {
    Stop-Process -Id $proc.ProcessId -Force
}
for ($i = 0; $i -lt 25; $i++) {
    if (@(Get-XMailboxProcesses).Count -eq 0) {
        Start-Sleep -Milliseconds 300
        exit 0
    }
    Start-Sleep -Milliseconds 200
}
exit 1
