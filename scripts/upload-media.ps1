param(
    [string]$ServerHost = "3.25.27.130",
    [string]$SshUser = "ec2-user",
    [string]$SshKeyPath = "C:\Users\HP\.ssh\jansi",
    [string]$RemoteAppDir = "/printeze-shop",
    [string]$LocalMediaPath = (Join-Path $PSScriptRoot "..\media")
)

$ErrorActionPreference = "Stop"

if ($ServerHost -notmatch '^[A-Za-z0-9.-]+$') {
    throw "ServerHost must be a hostname or IP address."
}
if ($SshUser -notmatch '^[A-Za-z_][A-Za-z0-9_-]*$') {
    throw "SshUser contains unsupported characters."
}
if ($RemoteAppDir -notmatch '^/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+$' -or $RemoteAppDir -match '(^|/)\.\.?(/|$)') {
    throw "RemoteAppDir must be an absolute Linux path without dot segments."
}

$sshCommand = Get-Command ssh -ErrorAction Stop
$scpCommand = Get-Command scp -ErrorAction Stop
$resolvedKey = (Resolve-Path -LiteralPath $SshKeyPath -ErrorAction Stop).Path
$resolvedMedia = (Resolve-Path -LiteralPath $LocalMediaPath -ErrorAction Stop).Path
if (-not (Get-Item -LiteralPath $resolvedMedia).PSIsContainer) {
    throw "Local media path is not a directory: $resolvedMedia"
}

$target = "${SshUser}@${ServerHost}"
$remoteMediaDir = "$RemoteAppDir/media"

Write-Host "Preparing $target`:$remoteMediaDir ..."
& $sshCommand.Source -i $resolvedKey -o IdentitiesOnly=yes $target "mkdir -p -- $remoteMediaDir"
if ($LASTEXITCODE -ne 0) {
    throw "Could not create the remote media directory (ssh exit code $LASTEXITCODE)."
}

Write-Host "Uploading $resolvedMedia to $target`:$RemoteAppDir/media/ ..."
& $scpCommand.Source -i $resolvedKey -o IdentitiesOnly=yes -r $resolvedMedia "${target}:$RemoteAppDir/"
if ($LASTEXITCODE -ne 0) {
    throw "Media upload failed (scp exit code $LASTEXITCODE)."
}

Write-Host "Media upload completed. Existing remote media files were not deleted."
