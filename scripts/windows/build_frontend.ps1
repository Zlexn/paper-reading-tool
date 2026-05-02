. (Join-Path $PSScriptRoot "common.ps1")
Write-PaperToolInfo "Building frontend through WSL"
Invoke-WslScript -ScriptPath "scripts/build_frontend.sh"
