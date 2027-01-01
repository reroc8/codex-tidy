[CmdletBinding()]
param(
    [string]$Target = (Join-Path $env:USERPROFILE ".codex\skills")
)

$ErrorActionPreference = "Stop"
$repository = Split-Path -Parent $MyInvocation.MyCommand.Path
$skills = @("codex-conversation-renamer", "codex-project-maintenance")

New-Item -ItemType Directory -Force -Path $Target | Out-Null

foreach ($skill in $skills) {
    $source = Join-Path $repository (Join-Path "skills" $skill)
    if (-not (Test-Path -LiteralPath $source -PathType Container)) {
        throw "Missing skill directory: $source"
    }

    $destination = Join-Path $Target $skill
    New-Item -ItemType Directory -Force -Path $destination | Out-Null

    Get-ChildItem -LiteralPath $source -Recurse -File | Where-Object {
        $_.FullName -notmatch '[\\/]__pycache__[\\/]'
    } | ForEach-Object {
        $relative = $_.FullName.Substring($source.Length).TrimStart('\', '/')
        $destinationFile = Join-Path $destination $relative
        $parent = Split-Path -Parent $destinationFile
        if (-not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Force -Path $parent | Out-Null
        }
        Copy-Item -LiteralPath $_.FullName -Destination $destinationFile -Force
    }

    Write-Output "installed $destination"
}
