[CmdletBinding()]
param([switch] $Backend)

# Checks the facade (tools/list) and, with -Backend, /health and /status.
# It never starts Chrome or the backend.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$mcpRoot = Split-Path -Parent $PSScriptRoot
$config = Join-Path (Split-Path -Parent $mcpRoot) 'web-proxy\.local\config.json'
if (-not [System.IO.File]::Exists($config)) {
    $config = Join-Path (Split-Path -Parent $mcpRoot) 'web-proxy\config\web-proxy.config.example.json'
    Write-Host 'No local config yet. Using the example file, which is enough for the facade check.'
}
$env:PYTHONPATH = $mcpRoot
Push-Location $mcpRoot
try {
    $component = 'facade'
    if ($Backend) { $component = 'backend' }
    & python -m scripts.check_mcp $component --config $config
    if ($LASTEXITCODE -ne 0) { throw "The $component check failed." }
}
finally {
    Pop-Location
}
