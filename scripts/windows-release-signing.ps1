# Reject unsigned, untrusted, mismatched or untimestamped release artifacts.
function Assert-MinaReleaseSignature([string]$Path) {
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or !$signature.TimeStamperCertificate -or
        !$signature.SignerCertificate -or $signature.SignerCertificate.Subject -eq $signature.SignerCertificate.Issuer -or
        $signature.SignerCertificate.Thumbprint -ne $env:MINA_SIGNER_THUMBPRINT) {
        throw "Public release requires a valid timestamped signature from the approved publisher on $Path."
    }
}

function Assert-MinaSigningConfiguration {
    if ($env:MINA_SIGNER_THUMBPRINT -notmatch '^[a-fA-F0-9]{40}$') {
        throw 'Set MINA_SIGNER_THUMBPRINT to the approved signing certificate thumbprint before a public release.'
    }
}

function Initialize-MinaQaSigning {
    if ($env:MINA_QA_SIGNER_THUMBPRINT -notmatch '^[0-9A-Fa-f]{40}$') {
        throw 'Set MINA_QA_SIGNER_THUMBPRINT to the local QA certificate thumbprint.'
    }
    $cert = Get-Item -LiteralPath "Cert:\CurrentUser\My\$env:MINA_QA_SIGNER_THUMBPRINT" -ErrorAction Stop
    if (!$cert.HasPrivateKey -or $cert.Subject -ne 'CN=MINA' -or $cert.Subject -ne $cert.Issuer -or
        $cert.NotBefore -gt (Get-Date) -or $cert.NotAfter -le (Get-Date) -or
        '1.3.6.1.5.5.7.3.3' -notin $cert.EnhancedKeyUsageList.ObjectId) {
        throw 'Expected a current MINA self-signed code-signing certificate with a private key.'
    }
    $sdk = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Windows Kits\10\bin'
    $tool = Get-ChildItem -Path "$sdk\10.*\x64\signtool.exe" -File |
        Sort-Object { [version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1
    if (!$tool) { throw 'Install Windows SDK x64 signing tools for MINA QA builds.' }
    $env:MINA_QA_SIGNTOOL = $tool.FullName
}

function Assert-MinaQaSignature([string]$Path) {
    $sig = Get-AuthenticodeSignature -LiteralPath $Path
    # Windows maps CERT_E_UNTRUSTEDROOT (0x800B0109) to UnknownError
    # on an unprovisioned build host. Reject every other verification error.
    $untrustedRoot = ([System.ComponentModel.Win32Exception]::new(-2146762487)).Message
    if ($sig.SignerCertificate.Thumbprint -ne $env:MINA_QA_SIGNER_THUMBPRINT -or
        !$sig.TimeStamperCertificate -or
        ($sig.Status -ne 'Valid' -and $sig.StatusMessage -ne $untrustedRoot)) {
        throw "Missing or incorrect MINA QA signature or timestamp on $Path"
    }
}
