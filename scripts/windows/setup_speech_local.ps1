param(
    [switch]$Install,
    [string]$Model = "tiny.en",
    [switch]$DownloadSmallModel
)

. (Join-Path $PSScriptRoot "common.ps1")

$forwardArgs = @()
if ($Install) {
    $forwardArgs += "--install"
}
if ($DownloadSmallModel) {
    $Model = "small"
}
$forwardArgs += "--model"
$forwardArgs += $Model
if ($DownloadSmallModel) {
    $forwardArgs += "--download-small-model"
}

Write-PaperToolInfo "Checking optional local speech scoring through WSL"
Invoke-WslScript -ScriptPath "scripts/setup_speech_local.sh" -Arguments $forwardArgs
