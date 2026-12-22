<#
.SYNOPSIS
One-step MINA Control Plane setup for Windows: install, upgrade, repair or remove.

.DESCRIPTION
Run from an elevated PowerShell. The setup
  * installs MinaAdministrator-<version>-Windows-x64.zip under Program Files,
  * keeps data, logs, keys and certificates under ProgramData with an ACL that
    only SYSTEM, Administrators and the service account (LOCAL SERVICE) can use,
  * generates the owner API key and the encryption key when none is supplied,
  * creates a self-signed HTTPS certificate (or installs a supplied PEM pair),
  * registers a start-at-boot scheduled task running as LOCAL SERVICE with a
    restart-on-failure supervisor (no third-party service wrapper),
  * opens the port in Windows Defender Firewall for the Control Plane program,
  * runs an authenticated health check and prints the URL and the key once.
Re-running is safe: keys, certificate and data are reused.

.EXAMPLE
.\control-plane-setup.ps1 -Archive .\MinaAdministrator-1.0.3-Windows-x64.zip
.EXAMPLE
.\control-plane-setup.ps1 -DryRun
.EXAMPLE
.\control-plane-setup.ps1 -Upgrade -Archive .\MinaAdministrator-1.0.4-Windows-x64.zip
.EXAMPLE
.\control-plane-setup.ps1 -Uninstall            # keeps data and keys; add -Purge to delete them
#>
[CmdletBinding()]
param(
    [string]$Archive,
    [string]$InstallDir,
    [string]$DataRoot,
    [int]$Port = 0,
    [string]$Bind,
    [switch]$NoTls,
    [string]$TlsCertPath,
    [string]$TlsKeyPath,
    [string[]]$TlsHostName = @(),
    [switch]$RegenerateCertificate,
    [switch]$NoFirewall,
    [ValidateSet('Domain', 'Private', 'Public', 'Any')][string[]]$FirewallProfile,
    [string]$TaskName,
    [string]$AnswerFile,
    [string]$KeyFile,
    [switch]$Upgrade,
    [switch]$Uninstall,
    [switch]$Purge,
    [switch]$NoStart,
    [switch]$Unattended,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

$script:SidSystem = 'S-1-5-18'
$script:SidAdministrators = 'S-1-5-32-544'
$script:SidLocalService = 'S-1-5-19'
$script:Changes = 0

# ------------------------------------------------------------------ helpers --

function Write-Step([string]$Message) { Write-Host "==> $Message" }

function Invoke-Change([string]$Description, [scriptblock]$Action) {
    # Every mutating step goes through here so -DryRun prints the plan instead.
    $script:Changes++
    if ($DryRun) { Write-Host "    would: $Description"; return $null }
    Write-Verbose $Description
    return & $Action
}

function Test-Administrator {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-AccountName([string]$Sid) {
    return (New-Object Security.Principal.SecurityIdentifier($Sid)).Translate([Security.Principal.NTAccount]).Value
}

function New-RandomSecret([int]$Bytes = 32) {
    $buffer = New-Object byte[] $Bytes
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($buffer) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($buffer).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

function Set-RestrictedAcl([string]$Path, [string]$ServiceRights) {
    # Replace inherited permissions: SYSTEM and Administrators full control, the
    # service account only what it needs. SIDs keep this locale independent.
    $container = Test-Path -LiteralPath $Path -PathType Container
    $inherit = ''
    if ($container) { $inherit = '(OI)(CI)' }
    $arguments = @($Path, '/inheritance:r', '/grant:r', "*$($script:SidSystem):$($inherit)F", "*$($script:SidAdministrators):$($inherit)F")
    if ($ServiceRights) { $arguments += "*$($script:SidLocalService):$($inherit)$ServiceRights" }
    $output = & icacls.exe @arguments 2>&1
    if ($LASTEXITCODE -ne 0) { throw "icacls failed for ${Path}: $output" }
}

function Write-ProtectedFile([string]$Path, [string]$Content, [string]$ServiceRights = 'R') {
    $folder = Split-Path -Parent $Path
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
    $temporary = "$Path.tmp"
    # The folder is already restricted, so the file never has broader access.
    [IO.File]::WriteAllText($temporary, $Content, (New-Object Text.UTF8Encoding($false)))
    Move-Item -LiteralPath $temporary -Destination $Path -Force
    Set-RestrictedAcl $Path $ServiceRights
}

function ConvertTo-DerLength([int]$Length) {
    if ($Length -lt 0x80) { return , [byte[]]@($Length) }
    $bytes = New-Object Collections.Generic.List[byte]
    while ($Length -gt 0) { $bytes.Insert(0, [byte]($Length -band 0xff)); $Length = $Length -shr 8 }
    return , [byte[]](@([byte](0x80 -bor $bytes.Count)) + $bytes.ToArray())
}

function ConvertTo-DerInteger([byte[]]$Value) {
    $start = 0
    while ($start -lt ($Value.Length - 1) -and $Value[$start] -eq 0) { $start++ }
    $trimmed = [byte[]]@($Value[$start..($Value.Length - 1)])
    if ($trimmed[0] -band 0x80) { $trimmed = [byte[]](@([byte]0) + $trimmed) }
    return , [byte[]](@([byte]0x02) + (ConvertTo-DerLength $trimmed.Length) + $trimmed)
}

function ConvertTo-Pem([string]$Label, [byte[]]$Der) {
    $base64 = [Convert]::ToBase64String($Der, [Base64FormattingOptions]::InsertLineBreaks)
    return "-----BEGIN $Label-----`n$($base64.Replace("`r`n", "`n"))`n-----END $Label-----`n"
}

function ConvertTo-RsaPrivateKeyPem([Security.Cryptography.RSAParameters]$Key) {
    # PKCS#1 RSAPrivateKey (RFC 8017 A.1.2); Windows PowerShell 5.1 has no PEM export.
    $body = New-Object Collections.Generic.List[byte]
    $body.AddRange([byte[]](0x02, 0x01, 0x00))
    foreach ($part in @($Key.Modulus, $Key.Exponent, $Key.D, $Key.P, $Key.Q, $Key.DP, $Key.DQ, $Key.InverseQ)) {
        $body.AddRange((ConvertTo-DerInteger $part))
    }
    $der = [byte[]](@([byte]0x30) + (ConvertTo-DerLength $body.Count) + $body.ToArray())
    return ConvertTo-Pem 'RSA PRIVATE KEY' $der
}

function Get-CertificateNames([string]$BindAddress, [string[]]$Extra) {
    $dns = New-Object Collections.Generic.List[string]
    $ips = New-Object Collections.Generic.List[string]
    $computer = [Net.Dns]::GetHostName()
    $fqdn = $computer
    try { $fqdn = [Net.Dns]::GetHostEntry($computer).HostName } catch { }
    foreach ($name in @($fqdn, $computer, 'localhost') + $Extra) {
        if ([string]::IsNullOrWhiteSpace($name)) { continue }
        $address = $null
        if ([Net.IPAddress]::TryParse($name, [ref]$address)) { if (-not $ips.Contains($address.ToString())) { $ips.Add($address.ToString()) } }
        elseif (-not $dns.Contains($name.ToLowerInvariant())) { $dns.Add($name.ToLowerInvariant()) }
    }
    foreach ($address in @('127.0.0.1', '::1')) { if (-not $ips.Contains($address)) { $ips.Add($address) } }
    if ($BindAddress -and $BindAddress -notin @('0.0.0.0', '::')) { if (-not $ips.Contains($BindAddress)) { $ips.Add($BindAddress) } }
    return @{ Dns = $dns.ToArray(); Ip = $ips.ToArray() }
}

function New-SelfSignedPem([string]$CertificateFile, [string]$KeyFile, [hashtable]$Names, [string]$Store = 'Cert:\LocalMachine\My') {
    $san = (@($Names.Dns | ForEach-Object { "DNS=$_" }) + @($Names.Ip | ForEach-Object { "IPAddress=$_" })) -join '&'
    $subject = 'CN=' + ($Names.Dns | Select-Object -First 1) + ', O=MINA Control Plane'
    # The legacy RSA provider (CAPI) allows a plaintext export of an exportable
    # key, which the PEM file for the Python listener needs; CNG keys do not.
    $certificate = New-SelfSignedCertificate -Subject $subject -CertStoreLocation $Store -KeyAlgorithm RSA -KeyLength 3072 `
        -Provider 'Microsoft Enhanced RSA and AES Cryptographic Provider' `
        -HashAlgorithm SHA256 -KeyExportPolicy Exportable -NotAfter (Get-Date).AddDays(825) -FriendlyName 'MINA Control Plane' `
        -KeyUsage DigitalSignature, KeyEncipherment `
        -TextExtension @("2.5.29.17={text}$san", '2.5.29.37={text}1.3.6.1.5.5.7.3.1', '2.5.29.19={critical}{text}ca=false')
    try {
        $rsa = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($certificate)
        $keyPem = ConvertTo-RsaPrivateKeyPem $rsa.ExportParameters($true)
        $certPem = ConvertTo-Pem 'CERTIFICATE' $certificate.RawData
        Write-ProtectedFile $KeyFile $keyPem 'R'
        Write-ProtectedFile $CertificateFile $certPem 'R'
        return $certificate.Thumbprint
    } finally {
        # Keep a single copy of the private key: the PEM file under ProgramData.
        Remove-Item -LiteralPath (Join-Path $Store $certificate.Thumbprint) -DeleteKey -ErrorAction SilentlyContinue
    }
}

function Get-PemCertificate([string]$Path) {
    $text = [IO.File]::ReadAllText($Path)
    $match = [regex]::Match($text, '-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----', 'Singleline')
    if (-not $match.Success) { throw "No PEM certificate in $Path" }
    $der = [Convert]::FromBase64String(($match.Groups[1].Value -replace '\s', ''))
    return [Security.Cryptography.X509Certificates.X509Certificate2]::new([byte[]]$der)
}

function Initialize-PinnedValidator {
    if (-not ('MinaSetupPin' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
public static class MinaSetupPin {
    public static string Thumbprint;
    public static RemoteCertificateValidationCallback Callback { get { return Check; } }
    public static bool Check(object sender, X509Certificate certificate, X509Chain chain, SslPolicyErrors errors) {
        return certificate != null && Thumbprint != null &&
            string.Equals(certificate.GetCertHashString(), Thumbprint, StringComparison.OrdinalIgnoreCase);
    }
}
'@
    }
}

function Invoke-ControlPlaneGet([string]$Url, [string]$Key, [string]$Thumbprint) {
    # HTTPS requests accept only the installed certificate (pinned by thumbprint).
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $request = [Net.HttpWebRequest]::Create($Url)
    $request.Timeout = 5000
    $request.Method = 'GET'
    $request.KeepAlive = $false  # a reused connection would skip the certificate pin
    $request.ConnectionGroupName = [guid]::NewGuid().ToString()
    if ($Thumbprint) {
        Initialize-PinnedValidator
        [MinaSetupPin]::Thumbprint = $Thumbprint
        $request.ServerCertificateValidationCallback = [MinaSetupPin]::Callback
    }
    if ($Key) { $request.Headers.Add('X-Admin-Key', $Key) }
    try {
        $response = $request.GetResponse()
    } catch [Net.WebException] {
        if ($_.Exception.Response) { return @{ Status = [int]$_.Exception.Response.StatusCode; Body = $null } }
        throw
    }
    try {
        $reader = New-Object IO.StreamReader($response.GetResponseStream())
        $text = $reader.ReadToEnd()
        $body = $null
        try { $body = $text | ConvertFrom-Json } catch { }
        return @{ Status = [int]$response.StatusCode; Body = $body }
    } finally { $response.Close() }
}

function Stop-ControlPlaneProcesses([string]$Folder) {
    $executable = Join-Path $Folder 'MinaAdministrator.exe'
    Get-CimInstance Win32_Process -Filter "Name = 'MinaAdministrator.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath -ieq $executable } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Get-FileSha256([string]$Path) { return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }

function Find-Archive {
    $candidates = @()
    foreach ($folder in @($PSScriptRoot, (Join-Path (Split-Path -Parent $PSScriptRoot) 'administrator\release'))) {
        if ($folder -and (Test-Path -LiteralPath $folder)) {
            $candidates += @(Get-ChildItem -LiteralPath $folder -Filter 'MinaAdministrator-*-Windows-x64.zip' -File -ErrorAction SilentlyContinue)
        }
    }
    if ($candidates.Count -gt 0) { return ($candidates | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName }
    # The script shipped inside an extracted distribution (bin\ or the root).
    foreach ($folder in @($PSScriptRoot, (Split-Path -Parent $PSScriptRoot))) {
        if ($folder -and (Test-Path -LiteralPath (Join-Path $folder 'MinaAdministrator.exe'))) { return $folder }
    }
    return $null
}

function Test-ProgramSource([string]$Path) {
    # Returns the folder that contains MinaAdministrator.exe (extracting a ZIP first).
    if (Test-Path -LiteralPath $Path -PathType Container) {
        if (-not (Test-Path -LiteralPath (Join-Path $Path 'MinaAdministrator.exe'))) { throw "$Path does not contain MinaAdministrator.exe" }
        if (-not (Test-Path -LiteralPath (Join-Path $Path '_internal'))) { throw "$Path is incomplete: the _internal folder is missing" }
        return $Path
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($Path)
    try {
        $names = @($zip.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
        foreach ($name in $names) { if ($name -match '(^|/)\.\.(/|$)' -or $name -match '^[A-Za-z]:' -or $name.StartsWith('/')) { throw "Unsafe entry in ${Path}: $name" } }
        if ($names -notcontains 'MinaAdministrator.exe') { throw "$Path is not a MinaAdministrator Windows distribution (MinaAdministrator.exe missing at the root)" }
        if (-not ($names | Where-Object { $_ -like '_internal/*' })) { throw "$Path is incomplete: _internal/ is missing" }
    } finally { $zip.Dispose() }
    return $null
}

function Get-SupervisorScript {
    return @'
# MINA Control Plane supervisor, started at boot by the "MINA Control Plane" scheduled task.
# Generated by scripts/control-plane-setup.ps1. Reads the protected configuration, starts
# MinaAdministrator.exe and restarts it after a failure. Never writes key values to a log.
param([Parameter(Mandatory = $true)][string]$ConfigFile)
$ErrorActionPreference = 'Stop'
$config = Get-Content -LiteralPath $ConfigFile -Raw | ConvertFrom-Json
$program = Split-Path -Parent $PSScriptRoot
$executable = Join-Path $program 'MinaAdministrator.exe'
$logDir = [string]$config.logDir
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$supervisorLog = Join-Path $logDir 'supervisor.log'
function Write-SupervisorLog([string]$Message) {
    Add-Content -LiteralPath $supervisorLog -Value ('{0} {1}' -f (Get-Date).ToString('o'), $Message) -Encoding UTF8
}
$names = @{ host = 'MINA_ADMIN_HOST'; port = 'MINA_ADMIN_PORT'; apiKey = 'MINA_ADMIN_API_KEY'; secretKey = 'MINA_ADMIN_SECRET_KEY';
            dataDir = 'MINA_ADMIN_DATA_DIR'; tlsCertFile = 'MINA_ADMIN_SSL_CERTFILE'; tlsKeyFile = 'MINA_ADMIN_SSL_KEYFILE' }
foreach ($name in $names.Keys) {
    $value = $config.$name
    if ($null -ne $value -and "$value" -ne '') { [Environment]::SetEnvironmentVariable($names[$name], "$value", 'Process') }
}
# A process left by a stopped task would hold the port.
Get-CimInstance Win32_Process -Filter "Name = 'MinaAdministrator.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -ieq $executable } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$delay = 5
while ($true) {
    $log = Join-Path $logDir 'administrator.log'
    if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -gt 50MB) {
        for ($index = 4; $index -ge 1; $index--) {
            $older = "$log.$index"
            if (Test-Path -LiteralPath $older) { Move-Item -LiteralPath $older -Destination "$log.$($index + 1)" -Force }
        }
        Move-Item -LiteralPath $log -Destination "$log.1" -Force
    }
    $started = Get-Date
    Write-SupervisorLog "starting $executable"
    $process = Start-Process -FilePath "$env:SystemRoot\System32\cmd.exe" -NoNewWindow -PassThru -WorkingDirectory $config.dataDir `
        -ArgumentList "/d /s /c `"`"$executable`" >> `"$log`" 2>&1`""
    $process.WaitForExit()
    $code = $process.ExitCode
    if ($code -eq 0) { Write-SupervisorLog 'stopped normally'; break }
    if (((Get-Date) - $started).TotalMinutes -ge 10) { $delay = 5 } else { $delay = [Math]::Min($delay * 2, 60) }
    Write-SupervisorLog "exited with code $code; restarting in $delay s"
    Start-Sleep -Seconds $delay
}
'@
}

# -------------------------------------------------------------- settings --

function Read-AnswerFile([string]$Path) {
    if (-not $Path) { return @{} }
    $json = Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
    $values = @{}
    foreach ($property in $json.PSObject.Properties) { $values[$property.Name.ToLowerInvariant()] = $property.Value }
    return $values
}

function Resolve-Setting([string]$Name, $Bound, $Answers, $State, $Default) {
    if ($PSBoundParameters.ContainsKey('Bound') -and $null -ne $Bound -and "$Bound" -ne '' -and "$Bound" -ne '0' -and "$Bound" -ne 'False') { return $Bound }
    $key = $Name.ToLowerInvariant()
    if ($Answers.ContainsKey($key) -and $null -ne $Answers[$key] -and "$($Answers[$key])" -ne '') { return $Answers[$key] }
    if ($State -and ($State.PSObject.Properties.Name -contains $Name) -and $null -ne $State.$Name -and "$($State.$Name)" -ne '') { return $State.$Name }
    return $Default
}

# ------------------------------------------------------------------- main --

function Invoke-Uninstall($Settings) {
    $taskName = $Settings.TaskName
    Write-Step "Removing the scheduled task '$taskName'"
    if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
        Invoke-Change "stop and unregister scheduled task $taskName" {
            Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
        } | Out-Null
    }
    Invoke-Change "stop MinaAdministrator.exe processes from $($Settings.InstallDir)" { Stop-ControlPlaneProcesses $Settings.InstallDir } | Out-Null
    if (Get-NetFirewallRule -Name $Settings.RuleName -ErrorAction SilentlyContinue) {
        Invoke-Change "remove firewall rule $($Settings.RuleName)" { Remove-NetFirewallRule -Name $Settings.RuleName } | Out-Null
    }
    if (Test-Path -LiteralPath $Settings.InstallDir) {
        Invoke-Change "delete program folder $($Settings.InstallDir)" { Remove-Item -LiteralPath $Settings.InstallDir -Recurse -Force } | Out-Null
    }
    $state = Join-Path $Settings.DataRoot 'install.json'
    if ($Purge) {
        if (-not $Unattended -and -not $DryRun) {
            $answer = Read-Host "Permanently delete $($Settings.DataRoot) (data, keys, certificate, logs)? Type delete to confirm"
            if ($answer -ne 'delete') { throw 'Cancelled' }
        }
        if (Test-Path -LiteralPath $Settings.DataRoot) {
            Invoke-Change "delete $($Settings.DataRoot) (data, keys, certificate, logs)" { Remove-Item -LiteralPath $Settings.DataRoot -Recurse -Force } | Out-Null
        }
        if ($DryRun) { Write-Host 'DRY RUN complete: nothing was changed.' } else { Write-Host 'MINA Control Plane removed completely.' }
    } else {
        if (Test-Path -LiteralPath $state) { Invoke-Change "remove $state" { Remove-Item -LiteralPath $state -Force } | Out-Null }
        if ($DryRun) { Write-Host 'DRY RUN complete: nothing was changed.'; return }
        Write-Host "MINA Control Plane removed. Kept data, keys, certificate and logs in $($Settings.DataRoot)."
        Write-Host 'Re-running the setup reuses them; -Uninstall -Purge deletes them.'
    }
}

$isAdmin = Test-Administrator
if (-not $isAdmin -and -not $DryRun) { throw 'Run this setup from an elevated PowerShell (Run as administrator), or add -DryRun for a pre-flight check.' }
if ($Purge -and -not $Uninstall) { throw '-Purge is only valid with -Uninstall.' }
if ($Upgrade -and $Uninstall) { throw 'Use either -Upgrade or -Uninstall.' }
if ([Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'This setup is for Windows. On Linux use scripts/linux/mina-cp-setup.sh.' }

$answers = Read-AnswerFile $AnswerFile
$defaultDataRoot = Join-Path $env:ProgramData 'MINA\ControlPlane'
$dataRootValue = [string](Resolve-Setting 'dataRoot' $DataRoot $answers $null $defaultDataRoot)
$statePath = Join-Path $dataRootValue 'install.json'
$state = $null
if (Test-Path -LiteralPath $statePath) { $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json }

$settings = @{
    InstallDir = [string](Resolve-Setting 'installDir' $InstallDir $answers $state (Join-Path $env:ProgramFiles 'MINA\ControlPlane'))
    DataRoot   = $dataRootValue
    TaskName   = [string](Resolve-Setting 'taskName' $TaskName $answers $state 'MINA Control Plane')
}
$settings.RuleName = 'MINA-ControlPlane-' + ($settings.TaskName -replace '[^A-Za-z0-9]', '')
$settings.ConfigDir = Join-Path $settings.DataRoot 'config'
$settings.DataDir = Join-Path $settings.DataRoot 'data'
$settings.LogDir = Join-Path $settings.DataRoot 'logs'
$installFull = [IO.Path]::GetFullPath($settings.InstallDir).TrimEnd('\') + '\'
$dataFull = [IO.Path]::GetFullPath($settings.DataRoot).TrimEnd('\') + '\'
if ($dataFull.StartsWith($installFull, [StringComparison]::OrdinalIgnoreCase) -or $installFull.StartsWith($dataFull, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'InstallDir and DataRoot must be separate folders so an upgrade keeps the data.'
}

if ($DryRun) { Write-Host 'DRY RUN: pre-flight checks only; nothing will be changed.' }
if (-not $isAdmin) { Write-Warning 'Not elevated: the real setup must run as administrator.' }

if ($Uninstall) { Invoke-Uninstall $settings; return }

# TLS, listener and firewall choices.
$tlsCertValue = [string](Resolve-Setting 'tlsCertPath' $TlsCertPath $answers $null '')
$tlsKeyValue = [string](Resolve-Setting 'tlsKeyPath' $TlsKeyPath $answers $null '')
if ([bool]$tlsCertValue -ne [bool]$tlsKeyValue) { throw 'Give -TlsCertPath and -TlsKeyPath together.' }
$noTlsValue = [bool]$NoTls -or ($answers.ContainsKey('notls') -and [bool]$answers['notls'])
if ($noTlsValue -and $tlsCertValue) { throw 'Use either -NoTls or -TlsCertPath/-TlsKeyPath.' }
$tlsMode = 'self-signed'
if ($noTlsValue) { $tlsMode = 'off' } elseif ($tlsCertValue) { $tlsMode = 'supplied' } elseif ($state -and -not $RegenerateCertificate) { $tlsMode = [string]$state.tlsMode }
if (-not $tlsMode) { $tlsMode = 'self-signed' }
$sameTls = $state -and ([string]$state.tlsMode -eq $tlsMode)
$rememberedBind = $null; $rememberedPort = $null
if ($sameTls) { $rememberedBind = $state.bind; $rememberedPort = $state.port }
$defaultBind = '127.0.0.1'; $defaultPort = 9080
if ($tlsMode -ne 'off') { $defaultBind = '0.0.0.0'; $defaultPort = 9443 }
$bindValue = [string](Resolve-Setting 'bind' $Bind $answers $null $null)
if (-not $bindValue) { $bindValue = [string]$rememberedBind }
if (-not $bindValue) { $bindValue = $defaultBind }
$portValue = [int](Resolve-Setting 'port' $Port $answers $null 0)
if (-not $portValue) { $portValue = [int]$rememberedPort }
if (-not $portValue) { $portValue = $defaultPort }
if ($portValue -lt 1 -or $portValue -gt 65535) { throw 'Port must be 1..65535.' }
$parsedBind = $null
if ($bindValue -notin @('0.0.0.0', '::') -and -not [Net.IPAddress]::TryParse($bindValue, [ref]$parsedBind)) { throw '-Bind must be an IP address, 0.0.0.0 or ::.' }
$loopback = $bindValue -in @('127.0.0.1', '::1') -or $bindValue.StartsWith('127.')
$firewallValue = -not ([bool]$NoFirewall -or ($answers.ContainsKey('nofirewall') -and [bool]$answers['nofirewall'])) -and -not $loopback
$profiles = @(Resolve-Setting 'firewallProfile' $FirewallProfile $answers $state @('Domain', 'Private'))
$extraNames = @($TlsHostName) + @(if ($answers.ContainsKey('tlshostname')) { $answers['tlshostname'] })
$extraNames = @($extraNames | Where-Object { $_ })

# Program source.
$archiveValue = [string](Resolve-Setting 'archive' $Archive $answers $null '')
if (-not $archiveValue -and -not (Test-Path -LiteralPath (Join-Path $settings.InstallDir 'MinaAdministrator.exe'))) { $archiveValue = Find-Archive }
$installed = Test-Path -LiteralPath (Join-Path $settings.InstallDir 'MinaAdministrator.exe')
if ($Upgrade -and -not $state) { throw "No installation found in $($settings.DataRoot); run without -Upgrade to install." }
if (-not $archiveValue -and -not $installed) { throw 'Pass -Archive MinaAdministrator-<version>-Windows-x64.zip (build it with scripts\build-administrator.ps1).' }
$archiveHash = ''
if ($archiveValue) {
    $archiveValue = (Resolve-Path -LiteralPath $archiveValue).Path
    Test-ProgramSource $archiveValue | Out-Null
    if (Test-Path -LiteralPath $archiveValue -PathType Leaf) { $archiveHash = Get-FileSha256 $archiveValue }
    else { $archiveHash = 'folder:' + (Get-FileSha256 (Join-Path $archiveValue 'MinaAdministrator.exe')) }
}
$replaceProgram = $archiveValue -and (-not $installed -or -not $state -or [string]$state.archiveSha256 -ne $archiveHash)
if ($replaceProgram -and $installed -and $state -and -not $Upgrade) {
    throw 'A different release is installed. Re-run with -Upgrade to replace it (data, keys and certificate are kept).'
}

Write-Host "MINA Control Plane one-step setup ($(if ($Upgrade) { 'upgrade' } elseif ($state) { 'repair/re-run' } else { 'new installation' }))"
Write-Host "  program   $($settings.InstallDir)$(if ($replaceProgram) { "  <- $archiveValue" })"
Write-Host "  data      $($settings.DataRoot)  (config, data, logs; SYSTEM/Administrators/LOCAL SERVICE only)"
Write-Host "  listener  ${bindValue}:$portValue  TLS $tlsMode  firewall $(if ($firewallValue) { 'open (' + ($profiles -join ',') + ')' } else { 'unchanged' })"
Write-Host "  task      '$($settings.TaskName)' at startup as LOCAL SERVICE, restarts on failure"
if ($tlsMode -eq 'off' -and -not $loopback) { Write-Warning 'Plain HTTP on a non-loopback address sends the owner key unencrypted. Use TLS for remote access.' }

# Pre-flight.
foreach ($command in @('Register-ScheduledTask', 'New-NetFirewallRule', 'New-SelfSignedCertificate', 'Get-NetTCPConnection')) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { throw "Required PowerShell command $command is not available on this Windows edition." }
}
$listener = @(Get-NetTCPConnection -State Listen -LocalPort $portValue -ErrorAction SilentlyContinue)
$ours = $false
foreach ($entry in $listener) {
    $owner = Get-CimInstance Win32_Process -Filter "ProcessId = $($entry.OwningProcess)" -ErrorAction SilentlyContinue
    if ($owner -and $owner.ExecutablePath -and $owner.ExecutablePath -ieq (Join-Path $settings.InstallDir 'MinaAdministrator.exe')) { $ours = $true }
}
if ($listener.Count -gt 0 -and -not $ours) { throw "Port $portValue is already in use by another program; choose -Port." }
if ($tlsMode -eq 'supplied') {
    foreach ($path in @($tlsCertValue, $tlsKeyValue)) { if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "TLS file not found: $path" } }
    $null = Get-PemCertificate $tlsCertValue
    if ([IO.File]::ReadAllText($tlsKeyValue) -notmatch '-----BEGIN (RSA |EC )?PRIVATE KEY-----') { throw "$tlsKeyValue is not an unencrypted PEM private key." }
}
Write-Host '  pre-flight checks passed'
if (-not $Unattended -and -not $DryRun -and [Environment]::UserInteractive) {
    $confirm = Read-Host 'Continue? [Y/n]'
    if ($confirm -and $confirm -notmatch '^(y|yes)$') { throw 'Cancelled' }
}

$serviceAccount = Get-AccountName $script:SidLocalService

# Folders and ACLs.
Write-Step 'Preparing folders under ProgramData'
Invoke-Change "create $($settings.DataRoot) with SYSTEM/Administrators full control and LOCAL SERVICE read" {
    New-Item -ItemType Directory -Force -Path $settings.DataRoot, $settings.ConfigDir, $settings.DataDir, $settings.LogDir | Out-Null
    Set-RestrictedAcl $settings.DataRoot 'RX'
    Set-RestrictedAcl $settings.ConfigDir 'RX'
    Set-RestrictedAcl $settings.DataDir 'M'
    Set-RestrictedAcl $settings.LogDir 'M'
} | Out-Null

# Keys.
$configFile = Join-Path $settings.ConfigDir 'control-plane.json'
$existing = $null
if (Test-Path -LiteralPath $configFile) { $existing = Get-Content -LiteralPath $configFile -Raw | ConvertFrom-Json }
$apiKey = [string](Resolve-Setting 'apiKey' $null $answers $null '')
if (-not $apiKey -and $existing) { $apiKey = [string]$existing.apiKey }
$generated = $false
if (-not $apiKey) { $apiKey = 'mina-owner_' + (New-RandomSecret 32); $generated = $true }
$secretKey = ''
if ($existing) { $secretKey = [string]$existing.secretKey }
$suppliedSecret = [string](Resolve-Setting 'secretKey' $null $answers $null '')
if ($secretKey -and $suppliedSecret -and $suppliedSecret -ne $secretKey) {
    throw 'A different encryption key is already installed; changing it would make stored secrets unreadable. Remove secretKey from the answer file.'
}
if (-not $secretKey) { $secretKey = $suppliedSecret }
if (-not $secretKey) { $secretKey = New-RandomSecret 48 }
if ($apiKey.Length -lt 16 -or $secretKey.Length -lt 16) { throw 'The owner API key and the encryption key must be at least 16 characters.' }
$keyGenerated = $generated -or ($state -and $state.keyGenerated -and $existing -and [string]$existing.apiKey -eq $apiKey)
$showKey = $keyGenerated -and ($generated -or -not ($state -and $state.keyShown))

# TLS.
$certFile = Join-Path $settings.ConfigDir 'tls\control-plane.crt'
$keyFileTls = Join-Path $settings.ConfigDir 'tls\control-plane.key'
$thumbprint = $null
if ($tlsMode -eq 'supplied') {
    Write-Step 'Installing the supplied TLS certificate'
    Invoke-Change "copy $tlsCertValue and $tlsKeyValue to $(Split-Path -Parent $certFile) (key readable by SYSTEM, Administrators and LOCAL SERVICE only)" {
        Write-ProtectedFile $certFile ([IO.File]::ReadAllText($tlsCertValue)) 'R'
        Write-ProtectedFile $keyFileTls ([IO.File]::ReadAllText($tlsKeyValue)) 'R'
    } | Out-Null
    $thumbprint = (Get-PemCertificate $tlsCertValue).Thumbprint
} elseif ($tlsMode -eq 'self-signed') {
    if ((Test-Path -LiteralPath $certFile) -and (Test-Path -LiteralPath $keyFileTls) -and -not $RegenerateCertificate -and $state -and [string]$state.tlsMode -eq 'self-signed') {
        Write-Step "Reusing the self-signed certificate $certFile"
        $thumbprint = (Get-PemCertificate $certFile).Thumbprint
    } else {
        $names = Get-CertificateNames $bindValue $extraNames
        Write-Step ('Generating a self-signed TLS certificate for ' + (($names.Dns + $names.Ip) -join ', '))
        $thumbprint = Invoke-Change "create a self-signed certificate (RSA 3072, 825 days) and export it to $certFile" {
            New-SelfSignedPem $certFile $keyFileTls $names
        }
    }
}

# Program files.
if ($replaceProgram) {
    Write-Step "Installing the program into $($settings.InstallDir)"
    if (Get-ScheduledTask -TaskName $settings.TaskName -ErrorAction SilentlyContinue) {
        Invoke-Change "stop scheduled task $($settings.TaskName)" { Stop-ScheduledTask -TaskName $settings.TaskName -ErrorAction SilentlyContinue } | Out-Null
    }
    Invoke-Change "stop running MinaAdministrator.exe from $($settings.InstallDir)" { Stop-ControlPlaneProcesses $settings.InstallDir; Start-Sleep -Seconds 2 } | Out-Null
    Invoke-Change "extract $archiveValue to a staging folder and swap it into $($settings.InstallDir)" {
        $parent = Split-Path -Parent $settings.InstallDir
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
        $staging = "$($settings.InstallDir).new"
        if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging -Recurse -Force }
        if (Test-Path -LiteralPath $archiveValue -PathType Container) { Copy-Item -LiteralPath $archiveValue -Destination $staging -Recurse }
        else { Expand-Archive -LiteralPath $archiveValue -DestinationPath $staging }
        $previous = "$($settings.InstallDir).previous"
        if (Test-Path -LiteralPath $previous) { Remove-Item -LiteralPath $previous -Recurse -Force }
        if (Test-Path -LiteralPath $settings.InstallDir) { Rename-Item -LiteralPath $settings.InstallDir -NewName (Split-Path -Leaf $previous) }
        Rename-Item -LiteralPath $staging -NewName (Split-Path -Leaf $settings.InstallDir)
        if (Test-Path -LiteralPath $previous) { Remove-Item -LiteralPath $previous -Recurse -Force -ErrorAction SilentlyContinue }
    } | Out-Null
}
$supervisor = Join-Path $settings.InstallDir 'bin\Run-ControlPlane.ps1'
Invoke-Change "write supervisor $supervisor" {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $supervisor) | Out-Null
    [IO.File]::WriteAllText($supervisor, (Get-SupervisorScript), (New-Object Text.UTF8Encoding($true)))
} | Out-Null

# Protected configuration (owner key, encryption key, listener and paths).
$config = [ordered]@{
    host = $bindValue; port = $portValue; apiKey = $apiKey; secretKey = $secretKey
    dataDir = $settings.DataDir; logDir = $settings.LogDir
}
if ($tlsMode -ne 'off') { $config.tlsCertFile = $certFile; $config.tlsKeyFile = $keyFileTls }
Write-Step "Writing $configFile (SYSTEM, Administrators and LOCAL SERVICE only)"
Invoke-Change "write $configFile" { Write-ProtectedFile $configFile ($config | ConvertTo-Json) 'R' } | Out-Null

# Scheduled task: start at boot as LOCAL SERVICE; the supervisor restarts the process.
Write-Step "Registering the scheduled task '$($settings.TaskName)'"
Invoke-Change "register task '$($settings.TaskName)' (at startup, $serviceAccount, restart on failure)" {
    $arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$supervisor`" -ConfigFile `"$configFile`""
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument $arguments -WorkingDirectory $settings.DataDir
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId $serviceAccount -LogonType ServiceAccount -RunLevel Limited
    $taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $settings.TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $taskSettings `
        -Description 'MINA Control Plane (scripts/control-plane-setup.ps1)' -Force | Out-Null
} | Out-Null

# Firewall.
if (Get-NetFirewallRule -Name $settings.RuleName -ErrorAction SilentlyContinue) {
    Invoke-Change "remove previous firewall rule $($settings.RuleName)" { Remove-NetFirewallRule -Name $settings.RuleName } | Out-Null
}
if ($firewallValue) {
    Write-Step "Opening TCP $portValue in Windows Defender Firewall ($($profiles -join ', '))"
    Invoke-Change "add inbound rule $($settings.RuleName) for MinaAdministrator.exe TCP $portValue" {
        New-NetFirewallRule -Name $settings.RuleName -DisplayName "MINA Control Plane (TCP $portValue)" -Direction Inbound -Action Allow `
            -Protocol TCP -LocalPort $portValue -Program (Join-Path $settings.InstallDir 'MinaAdministrator.exe') -Profile $profiles | Out-Null
    } | Out-Null
}

# State (no secrets).
$newState = [ordered]@{
    installDir = $settings.InstallDir; taskName = $settings.TaskName; bind = $bindValue; port = $portValue; tlsMode = $tlsMode
    firewallProfile = $profiles; firewall = $firewallValue; archiveSha256 = $(if ($archiveHash) { $archiveHash } elseif ($state) { [string]$state.archiveSha256 } else { '' })
    keyGenerated = [bool]$keyGenerated; keyShown = [bool]($state -and $state.keyShown -and -not $generated)
    updatedAt = (Get-Date).ToUniversalTime().ToString('o')
}
Invoke-Change "write $statePath" { Write-ProtectedFile $statePath ($newState | ConvertTo-Json) 'R' } | Out-Null

# Start and verify.
$probeHost = $bindValue
if ($bindValue -eq '0.0.0.0') { $probeHost = '127.0.0.1' } elseif ($bindValue -eq '::') { $probeHost = '[::1]' } elseif ($bindValue.Contains(':')) { $probeHost = "[$bindValue]" }
$scheme = 'http'
if ($tlsMode -ne 'off') { $scheme = 'https' }
$base = "${scheme}://${probeHost}:$portValue"
if (-not $NoStart) {
    Write-Step 'Starting the Control Plane'
    Invoke-Change "restart scheduled task $($settings.TaskName)" {
        Stop-ScheduledTask -TaskName $settings.TaskName -ErrorAction SilentlyContinue
        Stop-ControlPlaneProcesses $settings.InstallDir
        Start-ScheduledTask -TaskName $settings.TaskName
    } | Out-Null
    if (-not $DryRun) {
        Write-Step 'Health check (authenticated, certificate pinned)'
        $deadline = (Get-Date).AddSeconds(90)
        $health = $null
        while (-not $health) {
            try {
                $response = Invoke-ControlPlaneGet "$base/api/health" $null $thumbprint
                if ($response.Status -eq 200) { $health = $response.Body }
            } catch { }
            if (-not $health) {
                if ((Get-Date) -gt $deadline) {
                    $plain = $null
                    if ($thumbprint) { try { $plain = Invoke-ControlPlaneGet "http://${probeHost}:$portValue/api/health" $null $null } catch { } }
                    if ($plain -and $plain.Status -eq 200) { throw 'The installed program answers plain HTTP: it predates HTTPS support. Build the Windows distribution from this release (scripts\build-administrator.ps1) and run the setup with -Upgrade, or use -NoTls.' }
                    throw "The Control Plane did not become healthy within 90 s; inspect $($settings.LogDir)\administrator.log and supervisor.log."
                }
                Start-Sleep -Seconds 2
            }
        }
        if ($health.component -ne 'mina-control-plane') { throw "Port $portValue answers, but not as the MINA Control Plane." }
        $session = Invoke-ControlPlaneGet "$base/api/session" $apiKey $thumbprint
        if ($session.Status -ne 200) { throw "The Control Plane is running but refused the installed owner key (HTTP $($session.Status))." }
        Write-Host "    healthy: version $($health.version)"
    }
}

$publicHost = $bindValue
if ($bindValue -in @('0.0.0.0', '::')) { $publicHost = (Get-CertificateNames '127.0.0.1' @()).Dns[0] }
Write-Host ''
Write-Host "MINA Control Plane $(if ($NoStart) { 'installed (not started)' } else { 'ready' }): ${scheme}://${publicHost}:$portValue/"
if ($tlsMode -ne 'off') {
    Write-Host "  certificate: $certFile$(if ($thumbprint) { "  (thumbprint $thumbprint)" })"
    if ($tlsMode -eq 'self-signed') { Write-Host '  Data Planes and Studio: use that certificate as the CA bundle, or import it into Trusted Root on client machines.' }
}
Write-Host "  task: Get-ScheduledTask '$($settings.TaskName)'   logs: $($settings.LogDir)"
Write-Host "  keys: $configFile (back it up together with $($settings.DataDir))"
if ($DryRun) {
    Write-Host "DRY RUN complete: $($script:Changes) change(s) planned; nothing was changed."
} elseif ($showKey) {
    if ($KeyFile) {
        Write-ProtectedFile $KeyFile ($apiKey + "`n") $null
        Write-Host "The owner API key was written to $KeyFile (SYSTEM and Administrators only)."
    } else {
        Write-Host ''
        Write-Host ('=' * 72)
        Write-Host 'OWNER API KEY (shown once; store it in your password manager):'
        Write-Host ''
        Write-Host "    $apiKey"
        Write-Host ''
        Write-Host "It is kept in $configFile (administrators only)."
        Write-Host ('=' * 72)
    }
    $newState.keyShown = $true
    Write-ProtectedFile $statePath ($newState | ConvertTo-Json) 'R'
} else {
    Write-Host "  owner API key: unchanged (stored in $configFile)"
}
