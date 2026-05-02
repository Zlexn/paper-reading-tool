Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-RepoRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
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
    $wslRepoRoot = "/mnt/c/Users/张乐航/Desktop/英文学习软件"
    $wslScript = "$wslRepoRoot/$ScriptPath"
    $argString = ($Arguments | ForEach-Object { "'$_'" }) -join " "
    $command = "cd '$wslRepoRoot' && '$wslScript' $argString"
    & wsl.exe bash -lc $command
}
