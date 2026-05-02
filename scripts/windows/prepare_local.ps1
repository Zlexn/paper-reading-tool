. (Join-Path $PSScriptRoot "common.ps1")
Write-PaperToolInfo "Running local preparation through WSL"
Invoke-WslScript -ScriptPath "scripts/prepare_local.sh"
