# Build and install MINA Studio with a one-time key

Use the standard MINA Studio Windows build environment. The installer uses Windows
PowerShell and requires a Windows administrator to complete machine-wide setup.

## Build on the target Windows machine

1. Put the issued key file in a private folder on the target machine. It must
   contain the single 32-character key that the operator will enter in Setup.
2. Open PowerShell in the repository's `frontend` directory. Run the commands below,
   using the path to that key file and your desired release version.

   ```powershell
   npm.cmd ci --include=dev
   if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
   npm.cmd run docs:build
   if ($LASTEXITCODE -ne 0) { throw 'Documentation build failed.' }
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File ..\scripts\build-studio.ps1 -Version 1.0.3-key.1 -OneTimeKey -InstallKeyFile 'C:\MINA-Keys\Studio-Install-Key.txt'
   if ($LASTEXITCODE -ne 0) { throw 'Studio installer build failed.' }
   ```

3. Run `release\MINAStudio-1.0.3-key.1-Setup.exe`. Choose the install directory and
   paste the key from the same file into **Installation key**. Continue when ready
   to install. Setup records redemption before installing files, so a failure or
   cancellation after redemption requires a new key. Silent setup is disabled for
   this build.

The installer is bound to the Windows installation that supplied the machine
fingerprint at build time. The same key copied into a rebuild on the same Windows
installation remains redeemed. Each machine keeps its own offline redemption
record. Windows reimaging and restoration of a prior snapshot can change or restore
that record. Global redemption across hosts requires a shared activation service.

## Issue a different key

From `frontend`, generate a new private key file at a path that does not exist yet.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ..\scripts\new-studio-install-key.ps1 -GenerateKeyFile 'C:\MINA-Keys\Studio-Install-Key-Next.txt'
```

Use that file as `-InstallKeyFile` when building the replacement installer. Keep
key files outside source control and send them separately from Setup. The
installer contains a hash derived from the key and target fingerprint.
