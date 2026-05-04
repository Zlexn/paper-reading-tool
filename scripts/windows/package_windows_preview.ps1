. (Join-Path $PSScriptRoot "common.ps1")

$repoRoot = Get-RepoRoot
Write-PaperToolInfo "Packaging Windows preview through WSL"
Invoke-WslScript -ScriptPath "scripts/package_windows_preview.sh"
Write-PaperToolInfo "Preview output path: $(Join-Path $repoRoot 'dist\windows-preview')"
