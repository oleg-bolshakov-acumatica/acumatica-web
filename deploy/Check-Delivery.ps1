[CmdletBinding()]
param([Parameter(Mandatory)] [string] $Workspace)

# Verifies a delivered workspace without starting Chrome or the backend.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Delivery-Hash.ps1')
$root = (Get-Item -LiteralPath (Resolve-Path -LiteralPath $Workspace).Path).FullName
$failures = New-Object System.Collections.Generic.List[string]
function Fail([string] $Message) { $script:failures.Add($Message) }

$ledgerPath = Join-Path $root 'web-mcp\DELIVERY.json'
if (-not [System.IO.File]::Exists($ledgerPath)) { throw 'No web-mcp\DELIVERY.json. Run deploy\Install-Workspace.ps1 first.' }
$ledger = Get-Content -LiteralPath $ledgerPath -Raw -Encoding UTF8 | ConvertFrom-Json

foreach ($property in $ledger.files.PSObject.Properties) {
    $path = Join-Path $root ($property.Name -replace '/', '\')
    if (-not [System.IO.File]::Exists($path)) { Fail "missing: $($property.Name)"; continue }
    if (-not (Test-DeliveryHash $path $property.Value)) { Fail "edited locally: $($property.Name)" }
}

# Registration uses relative paths only and names the facade.
$registration = if ($ledger.client -eq 'claude') { '.mcp.json' } else { '.codex\config.toml' }
$text = ''
if ([System.IO.File]::Exists((Join-Path $root $registration))) { $text = [System.IO.File]::ReadAllText((Join-Path $root $registration)) }
if ($text -notmatch 'acumatica-site-mcp') { Fail "acumatica-site-mcp is not registered in $registration" }
if ($text -match '(?s)acumatica-site-mcp.*?[A-Za-z]:\\\\') { Fail "$registration holds an absolute path for acumatica-site-mcp" }

$ignore = ''
if ([System.IO.File]::Exists((Join-Path $root '.gitignore'))) { $ignore = [System.IO.File]::ReadAllText((Join-Path $root '.gitignore')) }
if ($ignore -notmatch '(?m)^/web-proxy/\.local/\*\s*$' -or
    $ignore -notmatch '(?m)^!/web-proxy/\.local/config\.json\s*$' -or
    $ignore -match '(?m)^/web-proxy/\.local/\s*$') {
    Fail '.gitignore must allow web-proxy/.local/config.json and ignore the rest of the directory.'
}

# The only script that may start the backend is web-proxy\Start.ps1. Look for other launchers.
$allowed = Join-Path $root 'web-proxy\Start.ps1'
$scan = Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in '.ps1', '.cmd', '.bat' -and $_.FullName -notmatch '\\(\.git|node_modules|code|tests)\\' -and $_.FullName -ne $allowed -and $_.FullName -notmatch '\\web-proxy\\Start\.ps1$' -and
        $_.FullName -notmatch '\\web-(mcp|proxy)\\(acumatica_|scripts\\Smoke|scripts\\Check)' }
foreach ($file in $scan) {
    if (Select-String -LiteralPath $file.FullName -Pattern 'acumatica_proxy|Start-Backend|web-proxy[\\/]Start' -Quiet) {
        Fail "possible launcher outside web-proxy\Start.ps1: $($file.FullName.Substring($root.Length + 1))"
    }
}
$hooks = Join-Path $root '.claude\settings.json'
if ([System.IO.File]::Exists($hooks) -and (Select-String -LiteralPath $hooks -Pattern 'acumatica_proxy|web-proxy' -Quiet)) {
    Fail '.claude\settings.json references web-proxy (a hook could start it)'
}

# Facade check: tools/list only.
$check = Join-Path $root 'web-mcp\scripts\Check-WebMcp.ps1'
& $check | Out-Null
if ($LASTEXITCODE -ne 0) { Fail 'Check-WebMcp.ps1 failed' }

if ($failures.Count -gt 0) {
    $failures | ForEach-Object { Write-Host "FAIL $_" -ForegroundColor Red }
    exit 1
}
Write-Host "Delivery OK: $($ledger.version), catalog $($ledger.catalog), client $($ledger.client)."
