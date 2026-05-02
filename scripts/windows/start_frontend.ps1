. (Join-Path $PSScriptRoot "common.ps1")
Write-PaperToolInfo "Starting frontend production server through WSL"
Invoke-WslScript -ScriptPath "scripts/start_frontend.sh"
