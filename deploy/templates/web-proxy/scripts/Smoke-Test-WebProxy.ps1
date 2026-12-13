[CmdletBinding()]
param()

# Calls /health and /status of the running backend. It does not start anything.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$mcpScript = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'web-mcp\scripts\Check-WebMcp.ps1'
& $mcpScript -Backend
