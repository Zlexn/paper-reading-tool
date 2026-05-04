param(
    [string]$Target = "dist/windows-preview"
)

. (Join-Path $PSScriptRoot "common.ps1")

$repoRoot = Get-RepoRoot
$targetPath = Join-Path $repoRoot $Target
if (-not (Test-Path $targetPath)) {
    throw "Distribution target not found: $targetPath"
}

$forbiddenNames = @(
    ".env",
    ".env.local",
    "paper",
    ".local",
    "node_modules",
    ".codex",
    "logs"
)

Get-ChildItem -LiteralPath $targetPath -Recurse -Force | ForEach-Object {
    if ($forbiddenNames -contains $_.Name) {
        throw "Forbidden distribution path found: $($_.FullName)"
    }
    if ($_.Extension -in @(".pdf", ".sqlite", ".sqlite3", ".db", ".webm", ".wav", ".mp3", ".log")) {
        throw "Forbidden user artifact extension found: $($_.FullName)"
    }
}

Write-PaperToolInfo "Distribution safety check passed for $targetPath"
