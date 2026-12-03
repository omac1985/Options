# Evening run for Windows Task Scheduler (weekdays, about 18:15 New York time).
# Starts the Theta Terminal if it is not already answering, then runs
# python -m options_model.daily from the repo root. Places no orders.
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

function Test-Theta {
    try { $c = New-Object System.Net.Sockets.TcpClient; $c.Connect("127.0.0.1", 25503); $c.Close(); return $true }
    catch { return $false }
}

if (-not (Test-Theta)) {
    Start-Process -WindowStyle Minimized -WorkingDirectory "$repo\theta" java "-jar ThetaTerminalv3.jar"
    for ($i = 0; $i -lt 36 -and -not (Test-Theta); $i++) { Start-Sleep -Seconds 5 }
}
python -m options_model.daily
exit $LASTEXITCODE
