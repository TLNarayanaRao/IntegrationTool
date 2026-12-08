param(
    [string]$TargetMachineFingerprint,
    [switch]$ShowMachineFingerprint,
    [string]$InstallKeyFile,
    [string]$GenerateKeyFile
)

$ErrorActionPreference = 'Stop'
function Hash-Text([string]$Value) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Value))).Replace('-', '').ToLowerInvariant()
    } finally { $sha.Dispose() }
}

if ($ShowMachineFingerprint -or -not $TargetMachineFingerprint) {
    $registry = [Microsoft.Win32.RegistryKey]::OpenBaseKey('LocalMachine', 'Registry64')
    try {
        $cryptography = $registry.OpenSubKey('SOFTWARE\Microsoft\Cryptography')
        try { $machine = [string]$cryptography.GetValue('MachineGuid') }
        finally { $cryptography.Dispose() }
    } finally { $registry.Dispose() }
    if ($machine -notmatch '^[0-9a-f-]{36}$') { throw 'Windows MachineGuid is unavailable or malformed.' }
    $TargetMachineFingerprint = Hash-Text $machine.Trim().ToLowerInvariant()
}
if ($ShowMachineFingerprint) { return $TargetMachineFingerprint }
if ($TargetMachineFingerprint -notmatch '^[0-9a-f]{64}$') {
    throw 'The target fingerprint must contain 64 hexadecimal characters.'
}

if ($InstallKeyFile -and $GenerateKeyFile) { throw 'Choose either an existing key file or a new key file.' }
if ($InstallKeyFile) {
    $key = (Get-Content -LiteralPath $InstallKeyFile -Raw).Trim().ToLowerInvariant()
    if ($key -notmatch '^[0-9a-f]{32}$') { throw 'The key file must contain exactly one 32-character hexadecimal key.' }
} else {
    $bytes = New-Object byte[] 16
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) }
    finally { $rng.Dispose() }
    $key = [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
}

if ($GenerateKeyFile) {
    $outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($GenerateKeyFile)
    $file = [IO.File]::Open($outputPath, [IO.FileMode]::CreateNew)
    try {
        $data = [Text.Encoding]::ASCII.GetBytes($key + [Environment]::NewLine)
        $file.Write($data, 0, $data.Length)
    } finally { $file.Dispose() }
    Write-Host "Installation key saved to $outputPath"
    return
}
$hash = Hash-Text ($TargetMachineFingerprint.ToLowerInvariant() + ':' + $key)
[pscustomobject]@{ Key = $key; Hash = $hash }
