# Trust MINA internal QA installers on Windows

These installers use a self-signed MINA certificate for internal testing. Public Windows trust and SmartScreen reputation are separate. Only provision Windows machines authorized for this QA program. Trust applies to other software signed with the same key, including future builds. Remove trust after testing.

## 1. Check the package

Copy the following files into one folder on the test machine. Open PowerShell in that folder. Only the public certificate is needed. Never transfer a private key.

- `MINA-QA.cer`
- `MINAStudio-1.0.5-qa.2-Setup.exe`
- `MINAControlPlane-1.0.5-qa.2-Setup.exe`
- `SHA256SUMS.txt`

Before importing the certificate, confirm the expected SHA-256 fingerprint with the build owner through a separate trusted channel. Check the installer hashes against the release manifest supplied by the build owner.

```powershell
$ErrorActionPreference = 'Stop'
$expected = '5B04A54534DB0954B67B64F1F8EE7DD4B9D572E9C59678D10BBEB13942D5E981'
$certPath = (Resolve-Path -LiteralPath '.\MINA-QA.cer').Path
if ((Get-FileHash -LiteralPath $certPath -Algorithm SHA256).Hash -ne $expected) {
    throw 'Wrong certificate. Stop and contact the build owner.'
}
$cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($certPath)
$cert | Format-List Subject, Thumbprint, NotBefore, NotAfter, HasPrivateKey
$installers = @('.\MINAStudio-1.0.5-qa.2-Setup.exe', '.\MINAControlPlane-1.0.5-qa.2-Setup.exe')
foreach ($file in $installers) {
    Get-FileHash -LiteralPath $file -Algorithm SHA256 | Format-List Path, Hash
    $signature = Get-AuthenticodeSignature -LiteralPath $file
    if ($signature.SignerCertificate.Thumbprint -ne $cert.Thumbprint -or !$signature.TimeStamperCertificate) {
        throw "Wrong signer or missing timestamp on $file"
    }
}
```

Expect subject `CN=MINA`, thumbprint `4631AAC4266B382099B88958915ECEBF87B91F03`, and `HasPrivateKey=False`. The certificate expires on 15 December 2029 in Arizona. Windows may display a different date in other time zones.

## 2. Trust the certificate for the test user

After confirming the certificate and file hashes, continue in the same PowerShell session. Review the Windows confirmation dialog before accepting the certificate.

```powershell
Import-Certificate -FilePath $certPath -CertStoreLocation 'Cert:\CurrentUser\Root'
```

For machine-wide deployment or installation under another administrator account, ask IT to verify the same fingerprint and deploy the certificate to **Local Computer → Trusted Root Certification Authorities** on the designated test machines. An authorized administrator can run step 1 in elevated PowerShell and use `Cert:\LocalMachine\Root` instead. Do not change enterprise policy or disable SmartScreen. A managed system may also enforce publisher or application allowlists.

## 3. Verify before installing

Open a fresh PowerShell session in the same folder and run these checks. Proceed only if both files pass. If the trust policy blocks installation, stop and contact IT.

```powershell
$expectedSigner = '4631AAC4266B382099B88958915ECEBF87B91F03'
foreach ($file in @('.\MINAStudio-1.0.5-qa.2-Setup.exe', '.\MINAControlPlane-1.0.5-qa.2-Setup.exe')) {
    $sig = Get-AuthenticodeSignature -LiteralPath $file
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Thumbprint -ne $expectedSigner -or !$sig.TimeStamperCertificate) {
        throw "Verification failed for $file. $($sig.StatusMessage)"
    }
    Write-Output "Verified $file, publisher $($sig.SignerCertificate.Subject)"
}
```

You can also inspect **Properties → Digital Signatures → MINA → Details** on each setup file. A timestamp proves when the signature was made. It does not establish public trust in MINA.

## 4. Remove trust after testing

For the current-user installation, remove just this certificate from the test user's Root store.

```powershell
Remove-Item -LiteralPath 'Cert:\CurrentUser\Root\4631AAC4266B382099B88958915ECEBF87B91F03' -Confirm
```

For machine-wide trust, ask IT to reverse its deployment. Keep the original build machine's Personal store intact. The private key cannot be exported.

## Rebuild on the original signing machine

Run in the original Windows user account from the repository root. The Windows x64 SDK, existing MINA build prerequisites and network access to DigiCert's timestamp service are required. Set a new QA version on subsequent releases. The build signs the project executables before packaging, then signs the installers. Keep `-QaSigning` separate from `-PublicRelease`.

```powershell
$env:MINA_QA_SIGNER_THUMBPRINT = '4631AAC4266B382099B88958915ECEBF87B91F03'
& .\scripts\build-studio.ps1 -Version 1.0.5-qa.2 -QaSigning
& .\scripts\build-control-plane-desktop.ps1 -Version 1.0.5-qa.2 -QaSigning
```

For a replacement signing machine, provision a new QA key and update the approved fingerprints. For production use the [public release process](WINDOWS_RELEASE_SECURITY.md).

Microsoft references include [Import-Certificate](https://learn.microsoft.com/en-us/powershell/module/pki/import-certificate) and [Get-AuthenticodeSignature](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/get-authenticodesignature).
