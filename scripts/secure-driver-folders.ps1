<#
.SYNOPSIS
Creates the machine-wide MINA driver folders and restricts them to administrators.

.DESCRIPTION
Every MINA Studio runtime on a host loads vendor JARs (JDBC, JMS) and SAP JCo
native libraries from C:\ProgramData\MINA Studio\drivers. By default Windows
lets standard users create folders under ProgramData, so on a shared host one
user could place code that runs in every other user's session. This script
makes Administrators the owner, removes inherited permissions, and grants
SYSTEM and Administrators full control and Users read and execute only.

The Studio installer runs it. Run it again as administrator after copying
drivers in with an account that changed the permissions.
#>
[CmdletBinding()]
param(
    [string]$Root = (Join-Path $env:ProgramData 'MINA Studio')
)
$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $identity.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this script from an elevated (administrator) PowerShell.'
}

$legacy = Join-Path $env:ProgramData ('Integration' + ' Fabric Studio')
$roots = @($Root) + @(if (Test-Path -LiteralPath $legacy) { $legacy })
foreach ($family in 'jdbc', 'jms', 'sap') {
    New-Item -ItemType Directory -Force -Path (Join-Path $Root "drivers\$family") | Out-Null
}

foreach ($folder in $roots) {
    # Well-known SIDs keep this working on non-English Windows.
    & icacls.exe $folder /setowner '*S-1-5-32-544' /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not set the owner of $folder (icacls exit $LASTEXITCODE)." }
    & icacls.exe $folder /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not restrict $folder (icacls exit $LASTEXITCODE)." }
    # Remove explicit grants left on files and folders below the root.
    & icacls.exe "$folder\*" /reset /T /C /Q | Out-Null
    Write-Host "Restricted $folder to administrators (users can read and run)."
}

# Machine-wide listener locks (one owner per SAP program ID across all users).
# Users may create and lock files here; the runtime never loads code from it.
$locks = Join-Path $Root 'locks'
New-Item -ItemType Directory -Force -Path $locks | Out-Null
& icacls.exe $locks /grant '*S-1-5-32-545:(OI)(CI)M' /Q | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not open $locks to users (icacls exit $LASTEXITCODE)." }
