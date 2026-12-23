# Windows PowerShell 5.1. The host never extracts or runs the archive.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Zip,
    [Parameter(Mandatory)][ValidatePattern('\A[0-9a-fA-F]{64}\z')][string]$Sha256,
    [switch]$SelfTest,
    [switch]$PrepareOnly
)
$ErrorActionPreference = 'Stop'
$client = Join-Path $env:SystemRoot 'System32\WindowsSandbox.exe'
if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -or !(Test-Path -LiteralPath $client -PathType Leaf)) {
    throw 'Requires x64 Windows PowerShell on a host with Windows Sandbox already enabled.'
}
$source = Get-Item -LiteralPath $Zip
if ($source.PSIsContainer -or $source.Extension -ne '.zip' -or $source.FullName -notmatch '^[A-Z]:\\') {
    throw 'Select a local Nova release ZIP.'
}
if ((Get-FileHash -LiteralPath $source.FullName -Algorithm SHA256).Hash -ne $Sha256) {
    throw 'Release SHA-256 mismatch.'
}
$root = Join-Path ([IO.Path]::GetTempPath()) ('NovaSandbox-' + [guid]::NewGuid().ToString('N'))
if ($root -notmatch '^[A-Z]:\\' -or $root.Contains('%')) { throw 'Requires a local temporary path without %.' }
$null = New-Item -ItemType Directory -Path $root
$stage = Join-Path $root 'Input'
$null = New-Item -ItemType Directory -Path $stage
$archive = Join-Path $stage 'Nova.zip'
# Copy the ZIP content alone, without source ACLs or alternate data streams.
$reader = [IO.File]::OpenRead($source.FullName)
try {
    $writer = [IO.File]::Open($archive, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try { $reader.CopyTo($writer) } finally { $writer.Dispose() }
} finally { $reader.Dispose() }
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Sha256) {
    throw 'Staged ZIP mismatch.'
}

[xml]$config = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'Sandbox.xml') -Raw
$config.Configuration.MappedFolders.MappedFolder.HostFolder = $stage
$body = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'Guest.txt')) -join ' '
$body = $body.Replace('HASH_VALUE', $Sha256).Replace('RUN_TEST', ('$' + $SelfTest.IsPresent.ToString()))
if ($body.Contains('"') -or $body.Contains('%')) { throw 'Invalid guest command.' }
$config.Configuration.LogonCommand.Command = 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe -NoLogo -NoProfile -NoExit -Command "' + $body + '"'
$file = Join-Path $root 'Nova.wsb'
$config.Save($file)
Write-Output $file
if (!$PrepareOnly) {
    Start-Process -FilePath $client -ArgumentList ('"' + $file + '"')
}
