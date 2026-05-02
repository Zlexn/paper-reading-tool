Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding

function Get-RepoRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}

function Convert-ToWslPath {
    param(
        [Parameter(Mandatory = $true)]
        [string]$WindowsPath
    )

    $normalized = $WindowsPath -replace "\\", "/"
    if ($normalized -match "^([A-Za-z]):/(.*)$") {
        $drive = $Matches[1].ToLowerInvariant()
        $rest = $Matches[2]
        return "/mnt/$drive/$rest"
    }

    throw "Unsupported Windows path for WSL conversion: $WindowsPath"
}

function Write-PaperToolInfo {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Message
    )
    Write-Host "[paper-tool] $Message"
}

function Invoke-WslScript {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ScriptPath,

        [string[]]$Arguments = @()
    )

    $repoRoot = Get-RepoRoot
    $wslRepoRoot = Convert-ToWslPath -WindowsPath $repoRoot
    $wslScript = "$wslRepoRoot/$ScriptPath"
    $argString = ($Arguments | ForEach-Object { "'$_'" }) -join " "
    $command = "cd '$wslRepoRoot' && '$wslScript' $argString"
    & wsl.exe bash -lc $command
}
