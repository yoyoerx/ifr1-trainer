<#
  BATC Flight Planner: BeyondATC link.
  While this window is open, www.simbrief.com on this PC points to a small local server
  that hands BeyondATC the plan last sent from the planner (data\batc\active-plan.json).
  Press Q (or Ctrl+C) to remove the hosts entries and the certificate again.
  -Undo:  only does that cleanup.
#>
param(
  [int]$Port = 443,
  [switch]$Undo,
  [switch]$ServeOnly,          # development only: no hosts/cert-store changes
  [string]$PfxPath             # development only
)
$ErrorActionPreference = 'Stop'
$HostName = 'www.simbrief.com'
$Subject  = 'CN=www.simbrief.com, O=BATC Flight Planner'
$Marker   = '# batc-flight-planner'
$Dir      = Join-Path (Split-Path -Parent $PSScriptRoot) 'data\batc'
$LogFile  = Join-Path $Dir 'link-log.txt'
$PlanFile = Join-Path $Dir 'active-plan.json'
$StatFile = Join-Path $Dir 'link-status.json'
$script:Fetched = 0
$Utf8     = New-Object System.Text.UTF8Encoding($false)

New-Item -ItemType Directory -Force $Dir | Out-Null

function Log([string]$m) {
  $line = '{0:yyyy-MM-dd HH:mm:ss}  {1}' -f (Get-Date), $m
  Write-Host $line
  [IO.File]::AppendAllText($LogFile, $line + "`r`n", $Utf8)
}

function Remove-HostsEntries {
  $p = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
  $enc = [Text.Encoding]::Default
  $old = [IO.File]::ReadAllLines($p, $enc)
  $new = @($old | Where-Object { -not $_.TrimEnd().EndsWith($Marker) })
  if ($new.Count -ne $old.Count) { [IO.File]::WriteAllLines($p, [string[]]$new, $enc) }
  ipconfig /flushdns | Out-Null
}

function Add-HostsEntries {
  $p = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
  $bak = Join-Path $Dir 'hosts-backup.txt'
  if (-not (Test-Path $bak)) { Copy-Item $p $bak }
  $enc = [Text.Encoding]::Default
  $new = @([IO.File]::ReadAllLines($p, $enc)) + "127.0.0.1 $HostName $Marker" + "::1 $HostName $Marker"
  [IO.File]::WriteAllLines($p, [string[]]$new, $enc)
  ipconfig /flushdns | Out-Null
}

function Remove-LinkCert {
  foreach ($s in 'My', 'Root') {
    Get-ChildItem "Cert:\LocalMachine\$s" | Where-Object { $_.Subject -eq $Subject } | ForEach-Object {
      if ($s -eq 'My') { Remove-Item $_.PSPath -DeleteKey } else { Remove-Item $_.PSPath }
    }
  }
}

function New-LinkCert {
  $c = New-SelfSignedCertificate -Type SSLServerAuthentication -Subject $Subject -DnsName $HostName `
       -CertStoreLocation 'Cert:\LocalMachine\My' -KeyAlgorithm RSA -KeyLength 2048 -HashAlgorithm SHA256 `
       -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddDays(2) -TextExtension @('2.5.29.19={text}CA=false')
  $pub = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2(,$c.RawData)
  $st  = New-Object System.Security.Cryptography.X509Certificates.X509Store('Root', 'LocalMachine')
  $st.Open('ReadWrite'); $st.Add($pub); $st.Close()
  return $c
}

function Undo-All {
  $bad = $false
  try { Remove-HostsEntries } catch { $bad = $true; Log "Could not clean the hosts file: $_" }
  try { Remove-LinkCert }     catch { $bad = $true; Log "Could not remove the certificate: $_" }
  if ($bad) { Log 'CLEANUP INCOMPLETE. Run scripts\batc-undo.cmd.' } else { Log 'Cleanup done: hosts entries and certificate removed.' }
}

function Get-Epoch { [int64]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) }
function Write-Status { try { [IO.File]::WriteAllText($StatFile, ('{"beat":' + (Get-Epoch) + ',"fetched":' + $script:Fetched + '}'), $Utf8) } catch { } }

function Send-Reply($stream, [string]$status, [byte[]]$body) {
  $h = "HTTP/1.1 $status`r`nContent-Type: application/json; charset=utf-8`r`nContent-Length: $($body.Length)`r`nConnection: close`r`n`r`n"
  $hb = [Text.Encoding]::ASCII.GetBytes($h)
  $stream.Write($hb, 0, $hb.Length)
  $stream.Write($body, 0, $body.Length)
  $stream.Flush()
}

function Serve-Client($client, $cert) {
  $ssl = $null
  try {
    $client.ReceiveTimeout = 5000; $client.SendTimeout = 10000
    $ns = $client.GetStream(); $ns.ReadTimeout = 5000; $ns.WriteTimeout = 10000
    $ssl = New-Object System.Net.Security.SslStream($ns, $false)
    try { $ssl.AuthenticateAsServer($cert, $false, [System.Security.Authentication.SslProtocols]::Tls12, $false) }
    catch { Log "TLS FAILED (a program refused the certificate): $($_.Exception.GetBaseException().Message)"; return }
    $buf = New-Object byte[] 8192; $req = ''
    while (-not $req.Contains("`r`n`r`n") -and $req.Length -lt 65536) {
      $n = $ssl.Read($buf, 0, $buf.Length); if ($n -le 0) { break }
      $req += [Text.Encoding]::ASCII.GetString($buf, 0, $n)
    }
    if (-not $req) { Log 'Connection opened, then closed without a request.'; return }
    $first = ($req -split "`r`n")[0]
    $ua = '(none)'; if ($req -match '(?im)^User-Agent:\s*(.+?)\s*$') { $ua = $Matches[1] }
    if ($first -match '^GET /api/xml\.fetcher\.php\?') {
      if (Test-Path $PlanFile) {
        Send-Reply $ssl '200 OK' ([IO.File]::ReadAllBytes($PlanFile))
        if ($ua -ne 'self-check') { $script:Fetched = Get-Epoch; Write-Status; Log "Plan sent to $ua" }
      } else {
        Send-Reply $ssl '400 Bad Request' ([Text.Encoding]::ASCII.GetBytes('{"fetch":{"status":"Error: No plan has been sent from the flight planner"}}'))
        if ($ua -ne 'self-check') { Log 'BeyondATC asked for a plan, but none has been sent from the planner yet.' }
      }
    } else {
      Send-Reply $ssl '404 Not Found' ([Text.Encoding]::ASCII.GetBytes('{}'))
      Log "NOT SERVED (404)  [$first]  client: $ua"
    }
  } catch { Log "Request error: $($_.Exception.GetBaseException().Message)" }
  finally { if ($ssl) { $ssl.Dispose() }; $client.Close() }
}

if (-not $ServeOnly) {
  $me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
  if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'This needs administrator rights. Use scripts\batc-start.cmd or scripts\batc-undo.cmd.'; exit 1
  }
}
if ($Undo) { Undo-All; Read-Host 'Press Enter to close'; exit 0 }

$listeners = @(); $job = $null; $changed = $false
try {
  Log '=== Link starting ==='
  if (-not $ServeOnly) { Remove-HostsEntries; Remove-LinkCert }   # clear leftovers from a closed window

  foreach ($ip in [Net.IPAddress]::Loopback, [Net.IPAddress]::IPv6Loopback) {
    try { $l = New-Object Net.Sockets.TcpListener($ip, $Port); $l.Start(); $listeners += $l }
    catch {
      if ($ip -eq [Net.IPAddress]::IPv6Loopback -and $listeners.Count) { Log "IPv6 loopback unavailable, using IPv4 only."; continue }
      throw "Port $Port on $ip is unavailable, probably because another program such as IIS or Docker uses it. ($($_.Exception.GetBaseException().Message))"
    }
  }

  if ($ServeOnly) { $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($PfxPath, 'x') }
  else {
    $changed = $true
    $cert = New-LinkCert
    Add-HostsEntries
    $job = Start-Job { param($u) $ProgressPreference = 'SilentlyContinue'
      [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
      (Invoke-WebRequest $u -UseBasicParsing -TimeoutSec 20 -UserAgent 'self-check').StatusCode
    } -ArgumentList "https://$HostName/api/xml.fetcher.php?json=1&userid=0"
  }
  Log 'LINK ON. Keep this window open while you load the flight in BeyondATC. Press Q here to turn it off.'
  $next = Get-Date

  $stop = $false
  while (-not $stop) {
    if ((Get-Date) -ge $next) { Write-Status; $next = (Get-Date).AddSeconds(4) }
    foreach ($l in $listeners) { while ($l.Pending()) { Serve-Client $l.AcceptTcpClient() $cert } }
    if ($job -and $job.State -ne 'Running' -and $job.State -ne 'NotStarted') {
      $err = $null
      Receive-Job $job -ErrorAction SilentlyContinue -ErrorVariable err | Out-Null
      if ($err -and "$err" -notmatch '400|No plan has been sent') { Log "Self-check FAILED: $err" } else { Log 'Self-check OK: Windows trusts the local server.' }
      Remove-Job $job -Force; $job = $null
    }
    if (-not [Console]::IsInputRedirected -and [Console]::KeyAvailable -and [Console]::ReadKey($true).Key -eq 'Q') { $stop = $true }
    Start-Sleep -Milliseconds 50
  }
}
catch { Log "STOPPED: $($_.Exception.Message)" }
finally {
  foreach ($l in $listeners) { $l.Stop() }
  if ($job) { Remove-Job $job -Force }
  if ($changed) { Undo-All }
  Remove-Item $StatFile -ErrorAction SilentlyContinue
}
if (-not $ServeOnly) { Read-Host 'Press Enter to close' }
