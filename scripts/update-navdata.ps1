<#
Recurring nav data refresh (run by Windows Task Scheduler, safe to run by hand).

  1. python -m datasrc.faa update      fetch the current FAA CIFP+NASR cycle (no-op if cached)
     python -m datasrc.dtpp update-index  fetch that cycle's chart list
  2. if X-Plane's installed faa2xp cycle is older than the newest cached cycle:
       faa2xp build                    stage the new files (does not touch X-Plane)
       faa2xp restore --yes            remove the old cycle, put originals back
       faa2xp install --yes            install the new cycle into Custom Data
  Building before restoring means a failed build never leaves X-Plane on stock data.
  Skips the X-Plane part while X-Plane is running (its files are in use).

Log: data\logs\update-navdata.log   Exit codes: 0 ok/no-op, 2 FAA data unavailable,
3 X-Plane running (retried next run), 1 any other failure.
#>
param(
    [string]$XPlane = "E:/SteamLibrary/steamapps/common/X-Plane 12",
    [string]$Python = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo
$LogDir = Join-Path $Repo "data\logs"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$Log = Join-Path $LogDir "update-navdata.log"
$env:PYTHONIOENCODING = "utf-8"

function Write-Log([string]$msg) {
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Add-Content -Path $Log -Value $line -Encoding utf8
    Write-Host $line   # not Write-Output: that would leak into Invoke-Py's return value
}

function Invoke-Py([string[]]$PyArgs) {
    Write-Log ("> python " + ($PyArgs -join " "))
    $out = & $Python @PyArgs 2>&1
    $code = $LASTEXITCODE
    foreach ($l in $out) { Write-Log ("    " + $l) }
    return $code
}

Write-Log "=== nav data update start ==="
try {
    $rc = Invoke-Py @("-m", "datasrc.faa", "update")
    if ($rc -eq 2) { Write-Log "FAA data not available yet; will retry next run"; exit 2 }
    if ($rc -ne 0) { Write-Log "datasrc.faa update failed (exit $rc)"; exit 1 }

    # chart list for the 530's Charts page; optional, so a failure does not stop the rest
    $rc = Invoke-Py @("-m", "datasrc.dtpp", "update-index")
    if ($rc -ne 0) { Write-Log "chart list not updated (exit $rc); the trainer can download it" }

    $newest = Get-ChildItem (Join-Path $Repo "data\faa") -Directory |
        Where-Object { Test-Path (Join-Path $_.FullName "manifest.json") } |
        Sort-Object Name | Select-Object -Last 1 -ExpandProperty Name
    $mfPath = Join-Path $XPlane "Custom Data\faa2xp-manifest.json"
    $installed = $null
    if (Test-Path $mfPath) { $installed = (Get-Content $mfPath -Raw | ConvertFrom-Json).cycle }
    Write-Log "newest cached cycle: $newest   X-Plane faa2xp cycle: $(if ($installed) { $installed } else { 'none' })"

    if ($installed -eq $newest) { Write-Log "X-Plane already current; nothing to do"; exit 0 }

    if (Get-Process | Where-Object { $_.ProcessName -like "X-Plane*" }) {
        Write-Log "X-Plane is running; skipping X-Plane update until next run"; exit 3
    }

    $rc = Invoke-Py @("-m", "faa2xp", "build", "--xplane", $XPlane, "--cycle", $newest)
    if ($rc -ne 0) { Write-Log "faa2xp build failed (exit $rc); X-Plane left untouched"; exit 1 }
    if ($installed) {
        $rc = Invoke-Py @("-m", "faa2xp", "restore", "--xplane", $XPlane, "--yes")
        if ($rc -ne 0) { Write-Log "faa2xp restore failed (exit $rc)"; exit 1 }
    }
    $rc = Invoke-Py @("-m", "faa2xp", "install", "--xplane", $XPlane, "--cycle", $newest, "--yes")
    if ($rc -ne 0) { Write-Log "faa2xp install failed (exit $rc); X-Plane is on stock data until fixed"; exit 1 }
    $rc = Invoke-Py @("-m", "faa2xp", "status", "--xplane", $XPlane)
    Write-Log "done: X-Plane moved from $(if ($installed) { $installed } else { 'stock' }) to $newest"
    exit 0
}
catch {
    Write-Log ("ERROR: " + $_)
    exit 1
}
