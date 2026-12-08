$ErrorActionPreference = 'Stop'
try {
    $machine, $key = $env:MINA_REDEEM_INPUT.Split(':')
    if ($machine -notmatch '^[0-9a-f-]{36}$' -or $key -notmatch '^[0-9a-f]{32}$') { exit 1 }
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        function Hash-Text([string]$Value) {
            [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Value))).Replace('-', '').ToLowerInvariant()
        }
        $fingerprint = Hash-Text $machine.ToLowerInvariant()
        [Console]::Write((Hash-Text ($fingerprint + ':' + $key.ToLowerInvariant())))
    } finally { $sha.Dispose() }
    exit 0
} catch { exit 1 }
