[CmdletBinding()]
param([switch] $Backend, [switch] $Invoke)

# Checks the facade (tools/list) and, with -Backend, /health and /status.
# It never starts Chrome or the backend.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$mcpRoot = Split-Path -Parent $PSScriptRoot
$workspace = Split-Path -Parent $mcpRoot
$env:PYTHONPATH = $mcpRoot
Push-Location $mcpRoot
try {
    $component = 'facade'
    if ($Backend) { $component = 'backend' }
    $arguments = @($component, '--workspace', $workspace)
    if ($Invoke -and -not $Backend) { $arguments += '--invoke' }
    & python -m scripts.check_mcp @arguments
    if ($LASTEXITCODE -ne 0) { throw "The $component check failed." }
}
finally {
    Pop-Location
}
