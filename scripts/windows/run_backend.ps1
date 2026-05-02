. (Join-Path $PSScriptRoot "common.ps1")
Write-PaperToolInfo "Starting backend through WSL"
Invoke-WslScript -ScriptPath "scripts/run_backend.sh"
