param([string]$Version = $env:FABRIC_VERSION, [ValidateSet('nsis','dir')][string]$Target = 'nsis', [switch]$PublicRelease, [switch]$QaSigning)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'windows-release-signing.ps1')
if ($QaSigning -and $PublicRelease) { throw 'QA signing cannot be used for public releases.' }
if ($PublicRelease) { Assert-MinaSigningConfiguration }
$builderConfig = 'control-plane-desktop/builder.cjs'
if ($QaSigning) {
    Initialize-MinaQaSigning
    $builderConfig = 'scripts/qa-control-plane.cjs'
}
$frontend = Join-Path (Split-Path -Parent $PSScriptRoot) 'frontend'
if ([string]::IsNullOrWhiteSpace($Version)) { $Version = (Get-Content (Join-Path $frontend 'package.json') -Raw | ConvertFrom-Json).version }
if ($Version -notmatch '^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$') { throw 'Supply a semantic version, e.g. 1.2.0.' }
Push-Location $frontend
$previousVersion = $env:MINA_CP_VERSION
try {
    if (!(Test-Path 'node_modules/.bin/electron-builder.cmd')) { throw 'Run npm ci in frontend first.' }
    # No release may ship a known-vulnerable npm package, build tools included.
    & npm.cmd run audit:deps
    if ($LASTEXITCODE -ne 0) { throw 'npm dependency vulnerability audit failed. Fix or override the reported package; see docs/BUILDING_AND_DISTRIBUTION.md.' }
    & node --test control-plane-desktop/policy.test.cjs control-plane-desktop/lifecycle.test.cjs
    if ($LASTEXITCODE -ne 0) { throw 'Desktop client tests failed.' }
    if (!(Test-Path 'node_modules/electron/dist/electron.exe')) {
        & node node_modules/electron/install.js
        if ($LASTEXITCODE -ne 0) { throw 'Electron binary download failed.' }
    }
    $env:MINA_CP_VERSION = $Version
    & .\node_modules\.bin\electron-builder.cmd --config $builderConfig --win $Target
    if ($LASTEXITCODE -ne 0) { throw 'Control Plane desktop packaging failed.' }
    if ($QaSigning) {
        $output = if ($env:MINA_CP_OUTPUT) { $env:MINA_CP_OUTPUT } else { Join-Path $frontend 'release-control-plane' }
        Assert-MinaQaSignature (Join-Path $output 'win-unpacked\MINA Control Plane.exe')
        if ($Target -eq 'nsis') { Assert-MinaQaSignature (Join-Path $output "MINAControlPlane-$Version-Setup.exe") }
    }
    if ($PublicRelease) {
        $output = if ($env:MINA_CP_OUTPUT) { $env:MINA_CP_OUTPUT } else { Join-Path $frontend 'release-control-plane' }
        Assert-MinaReleaseSignature (Join-Path $output 'win-unpacked\MINA Control Plane.exe')
        if ($Target -eq 'nsis') { Assert-MinaReleaseSignature (Join-Path $output "MINAControlPlane-$Version-Setup.exe") }
    }
    Write-Host "Windows client ready under $frontend/release-control-plane. No Python backend is bundled."
} finally { $env:MINA_CP_VERSION = $previousVersion; Pop-Location }
