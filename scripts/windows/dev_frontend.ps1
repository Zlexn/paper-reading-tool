. (Join-Path $PSScriptRoot "common.ps1")
Write-PaperToolInfo "Starting frontend dev server through WSL"
Invoke-WslScript -ScriptPath "scripts/dev_frontend.sh"
