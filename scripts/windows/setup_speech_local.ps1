. (Join-Path $PSScriptRoot "common.ps1")
Write-PaperToolInfo "Checking optional local speech scoring through WSL"
Invoke-WslScript -ScriptPath "scripts/setup_speech_local.sh" -Arguments $args
