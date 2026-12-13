[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)] [string] $Workspace,
    [Parameter(Mandatory)] [ValidateSet('claude', 'codex')] [string] $Client,
    [switch] $Update,
    [switch] $ApplyDocs,
    [switch] $Force
)

# Delivers the Acumatica site toolkit into an engineering workspace as a vendored copy.
# Idempotent: a second run changes nothing. Never touches web-proxy\.local, never starts
# the backend or Chrome. Only relative paths are written to configuration files.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$source = Split-Path -Parent $PSScriptRoot
$manifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$target = (Resolve-Path -LiteralPath $Workspace).Path
$utf8 = New-Object System.Text.UTF8Encoding($false)
$report = New-Object System.Collections.Generic.List[string]

function Get-Hash([string] $Path) {
    # .NET hashing keeps reads working in a -WhatIf run, where Get-FileHash returns nothing.
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [System.IO.File]::OpenRead($Path)
        try { return ([BitConverter]::ToString($sha.ComputeHash($stream)) -replace '-', '').ToLowerInvariant() }
        finally { $stream.Dispose() }
    }
    finally { $sha.Dispose() }
}

function Write-Text([string] $Path, [string] $Text) {
    [void] [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($Path))
    [System.IO.File]::WriteAllText($Path, $Text, $utf8)
}

function Test-Excluded([string] $Relative) {
    foreach ($part in $Relative -split '[\\/]') {
        foreach ($pattern in $manifest.exclude) {
            if ($part -like $pattern) { return $true }
        }
    }
    return $false
}

function Get-Plan {
    # Returns @{ Dest = relative destination (forward slashes); Source = absolute path }.
    $plan = [ordered]@{}
    foreach ($entry in $manifest.entries) {
        $only = $entry.PSObject.Properties['client']
        if ($null -ne $only -and $only.Value -ne $Client) { continue }
        $from = Join-Path $source $entry.source
        if ($entry.kind -eq 'file') {
            $plan[$entry.dest] = $from
            continue
        }
        foreach ($file in Get-ChildItem -LiteralPath $from -Recurse -File) {
            $relative = $file.FullName.Substring($from.Length).TrimStart('\', '/')
            if (Test-Excluded $relative) { continue }
            $plan[($entry.dest + '/' + ($relative -replace '\\', '/'))] = $file.FullName
        }
    }
    return $plan
}

$plan = Get-Plan
$ledgerPath = Join-Path $target $manifest.ledger
$ledger = @{}
if ([System.IO.File]::Exists($ledgerPath)) {
    $stored = Get-Content -LiteralPath $ledgerPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($property in $stored.files.PSObject.Properties) { $ledger[$property.Name] = $property.Value }
}
elseif (-not $Update -and ([System.IO.Directory]::Exists((Join-Path $target 'web-mcp')) -or
        [System.IO.Directory]::Exists((Join-Path $target 'web-proxy')))) {
    throw 'web-mcp or web-proxy already exists without a delivery ledger. Review it, then use -Update -Force to take it over.'
}

$drift = New-Object System.Collections.Generic.List[string]
$copied = 0
$unchanged = 0
$hashes = [ordered]@{}
foreach ($dest in $plan.Keys) {
    $from = $plan[$dest]
    $to = Join-Path $target ($dest -replace '/', '\')
    $new = Get-Hash $from
    $hashes[$dest] = $new
    if ([System.IO.File]::Exists($to)) {
        $current = Get-Hash $to
        if ($current -eq $new) { $unchanged++; continue }
        $recorded = $null
        if ($ledger.ContainsKey($dest)) { $recorded = $ledger[$dest] }
        if ($current -ne $recorded -and -not $Force) {
            $drift.Add($dest)
            # Keep the recorded hash so the edit stays visible as drift on the next run.
            if ($ledger.ContainsKey($dest)) { $hashes[$dest] = $ledger[$dest] }
            continue
        }
    }
    if ($PSCmdlet.ShouldProcess($dest, 'Copy')) {
        [void] [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($to))
        [System.IO.File]::Copy($from, $to, $true)
    }
    $copied++
}

# Remove managed files that left the manifest, only when nobody edited them.
$removed = 0
foreach ($dest in @($ledger.Keys)) {
    if ($plan.Contains($dest)) { continue }
    $to = Join-Path $target ($dest -replace '/', '\')
    if ([System.IO.File]::Exists($to) -and ((Get-Hash $to) -eq $ledger[$dest] -or $Force)) {
        if ($PSCmdlet.ShouldProcess($dest, 'Remove')) { [System.IO.File]::Delete($to) }
        $removed++
    }
}

# Provision the local state the backend and the facade read: config and token. Nothing is started.
# Existing files are never overwritten. Training logins and passwords are added by the operator.
$localDir = Join-Path $target 'web-proxy\.local'
$localConfig = Join-Path $localDir 'config.json'
if (-not [System.IO.File]::Exists($localConfig)) {
    if ($PSCmdlet.ShouldProcess('web-proxy/.local', 'Create config.json and backend.token')) {
        [void] [System.IO.Directory]::CreateDirectory($localDir)
        $example = [System.IO.File]::ReadAllText((Join-Path $source 'examples\backend.config.json'))
        Write-Text $localConfig $example
        $tokenPath = Join-Path $localDir 'backend.token'
        if (-not [System.IO.File]::Exists($tokenPath)) {
            $random = [byte[]]::new(32)
            $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
            try { $generator.GetBytes($random) } finally { $generator.Dispose() }
            Write-Text $tokenPath ([Convert]::ToBase64String($random).TrimEnd('=').Replace('+', '-').Replace('/', '_'))
        }
    }
    $report.Add('created web-proxy/.local/config.json and backend.token')
}

# Registration: relative paths only. The client resolves them from the session directory.
function Format-Json($Value, [int] $Level = 0) {
    # Two-space JSON in the style of the existing files, so a merge changes only the added lines.
    $pad = '  ' * ($Level + 1)
    $close = '  ' * $Level
    if ($null -eq $Value) { return 'null' }
    if ($Value -is [System.Management.Automation.PSCustomObject]) {
        $map = [ordered]@{}
        foreach ($property in $Value.PSObject.Properties) { $map[$property.Name] = $property.Value }
        $Value = $map
    }
    if ($Value -is [System.Collections.IDictionary]) {
        if ($Value.Count -eq 0) { return '{}' }
        $items = foreach ($key in $Value.Keys) { $pad + (ConvertTo-Json -InputObject ([string] $key)) + ': ' + (Format-Json $Value[$key] ($Level + 1)) }
        return "{`n" + ($items -join ",`n") + "`n$close}"
    }
    if ($Value -is [System.Collections.IEnumerable] -and $Value -isnot [string]) {
        $list = @($Value)
        if ($list.Count -eq 0) { return '[]' }
        $items = foreach ($item in $list) { $pad + (Format-Json $item ($Level + 1)) }
        return "[`n" + ($items -join ",`n") + "`n$close]"
    }
    if ($Value -is [bool]) { return $Value.ToString().ToLowerInvariant() }
    if ($Value -is [string]) { return ConvertTo-Json -InputObject $Value }
    return [string] $Value
}

function Register-Claude {
    $path = Join-Path $target '.mcp.json'
    $root = [ordered]@{}
    if ([System.IO.File]::Exists($path)) {
        $json = ConvertFrom-Json -InputObject (Get-Content -LiteralPath $path -Raw -Encoding UTF8)
        foreach ($property in $json.PSObject.Properties) { $root[$property.Name] = $property.Value }
    }
    $servers = [ordered]@{}
    if ($root.Contains('mcpServers')) {
        foreach ($property in $root['mcpServers'].PSObject.Properties) { $servers[$property.Name] = $property.Value }
    }
    $servers['acumatica-site-mcp'] = [ordered]@{
        type = 'stdio'
        command = 'python'
        args = @('-m', 'acumatica_mcp', '--config', 'web-proxy/.local/config.json')
        env = [ordered]@{ PYTHONPATH = 'web-mcp' }
    }
    $root['mcpServers'] = $servers
    return $path, ((Format-Json $root) + "`n")
}

function Register-Codex {
    $path = Join-Path $target '.codex\config.toml'
    $names = & python -c "import sys; sys.path.insert(0, sys.argv[1]); import acumatica_contract as c; print(','.join(c.TOOLS))" $source
    if ($LASTEXITCODE -ne 0) { throw 'Cannot read the tool catalog.' }
    $list = ($names.Trim().Split(',') | ForEach-Object { '"' + $_ + '"' }) -join ', '
    $block = @"
# BEGIN acumatica-site-mcp (managed by deploy/Install-Workspace.ps1)
[mcp_servers.acumatica-site-mcp]
command = "python"
# Paths resolve from the Codex session working directory.
args = ["-m", "acumatica_mcp", "--config", "web-proxy/.local/config.json"]
env = { PYTHONPATH = "web-mcp" }
startup_timeout_sec = 20
tool_timeout_sec = 130
enabled_tools = [$list]
# END acumatica-site-mcp
"@ -replace "`r`n", "`n"
    $text = ''
    if ([System.IO.File]::Exists($path)) { $text = [System.IO.File]::ReadAllText($path) }
    $pattern = '(?s)# BEGIN acumatica-site-mcp.*?# END acumatica-site-mcp'
    if ($text -match $pattern) { $text = [regex]::Replace($text, $pattern, { param($m) $block }) }
    else { $text = $text.TrimEnd() + "`n`n" + $block + "`n" }
    return $path, $text
}

if ($Client -eq 'claude') { $path, $text = Register-Claude } else { $path, $text = Register-Codex }
$existing = ''
if ([System.IO.File]::Exists($path)) { $existing = [System.IO.File]::ReadAllText($path) }
if ($existing.Replace("`r`n", "`n") -ne $text.Replace("`r`n", "`n")) {
    if ($PSCmdlet.ShouldProcess($path, 'Register acumatica-site-mcp')) { Write-Text $path $text }
    $report.Add("registered in $($path.Substring($target.Length + 1))")
}

# .gitignore lines
$ignorePath = Join-Path $target '.gitignore'
$ignore = ''
if ([System.IO.File]::Exists($ignorePath)) { $ignore = [System.IO.File]::ReadAllText($ignorePath) }
foreach ($line in $manifest.gitignore) {
    if (($ignore -split "`r?`n") -notcontains $line) {
        if ($PSCmdlet.ShouldProcess('.gitignore', "Add $line")) {
            $ignore = $ignore.TrimEnd() + "`n`n# Acumatica site toolkit local state.`n$line`n"
            Write-Text $ignorePath $ignore
        }
        $report.Add("added $line to .gitignore")
    }
}

# Router, README, and workflow-skill snippets. Applied only on request.
$snippetDir = Join-Path $PSScriptRoot 'snippets'
$router = if ($Client -eq 'claude') { 'CLAUDE.md' } else { 'AGENTS.md' }
function Set-MarkedBlock([string] $File, [string] $Name, [string] $Body, [string] $After) {
    $path = Join-Path $target $File
    if (-not [System.IO.File]::Exists($path)) { $report.Add("skipped $Name ($File is missing)"); return }
    $text = [System.IO.File]::ReadAllText($path).Replace("`r`n", "`n")
    $begin = "<!-- BEGIN site-toolkit:$Name -->"
    $end = "<!-- END site-toolkit:$Name -->"
    $block = "$begin`n$($Body.Replace("`r`n", "`n").Trim())`n$end"
    $pattern = '(?s)' + [regex]::Escape($begin) + '.*?' + [regex]::Escape($end)
    if ($text -match $pattern) { $new = [regex]::Replace($text, $pattern, { param($m) $block }) }
    elseif ($After -and $text -match [regex]::Escape($After)) {
        $index = $text.IndexOf($After)
        $lineEnd = $text.IndexOf("`n", $index)
        if ($lineEnd -lt 0) { $lineEnd = $text.Length }
        $new = $text.Insert($lineEnd, "`n$block")
    }
    else { $new = $text.TrimEnd() + "`n`n$block`n" }
    if ($new -ne $text) {
        if ($PSCmdlet.ShouldProcess("$File [$Name]", 'Apply snippet')) { Write-Text $path $new }
        $report.Add("snippet $Name applied to $File")
    }
}
if ($ApplyDocs) {
    foreach ($file in Get-ChildItem -LiteralPath $snippetDir -Filter '*.md') {
        if ($file.Name -eq 'workflow-pointer.md') { continue }
        $name = [System.IO.Path]::GetFileNameWithoutExtension($file.Name)
        $body = [System.IO.File]::ReadAllText($file.FullName).Replace('{{ROUTER}}', $router).Replace('{{CLIENT}}', $Client)
        $destination = $router
        if ($name -like 'readme-*') { $destination = 'README.md' }
        Set-MarkedBlock -File $destination -Name $name -Body $body -After ''
    }
}

if ($ApplyDocs) {
    $pointer = [System.IO.File]::ReadAllText((Join-Path $snippetDir 'workflow-pointer.md'))
    $skillRoot = if ($Client -eq 'claude') { '.claude/skills' } else { '.agents/skills' }
    foreach ($skill in $manifest.workflow_skills) {
        Set-MarkedBlock -File "$skillRoot/$skill/SKILL.md" -Name 'pointer' -Body $pointer -After ''
    }
}

# Ledger and version stamp.
$catalog = (& python -c "import sys; sys.path.insert(0, sys.argv[1]); import acumatica_contract as c; print(c.VERSION, c.CATALOG)" $source).Trim()
$stamp = $catalog.Split(' ')
$ledgerOut = [ordered]@{ version = $stamp[0]; catalog = $stamp[1]; client = $Client; files = $hashes }
if ($PSCmdlet.ShouldProcess($manifest.ledger, 'Write ledger')) {
    Write-Text $ledgerPath ((ConvertTo-Json -InputObject $ledgerOut -Depth 5) + "`n")
    Write-Text (Join-Path $target 'web-mcp\VERSION') "$($stamp[0]) $($stamp[1])`n"
}

Write-Host "Toolkit $($stamp[0]) (catalog $($stamp[1])) -> $target [$Client]"
Write-Host "Files: $copied copied, $unchanged unchanged, $removed removed, $($drift.Count) drifted."
foreach ($line in $report) { Write-Host "  $line" }
if ($drift.Count -gt 0) {
    Write-Host 'Locally edited managed files were left alone (use -Force to overwrite):' -ForegroundColor Yellow
    foreach ($item in $drift) { Write-Host "  $item" -ForegroundColor Yellow }
}
if (-not $ApplyDocs) { Write-Host 'Router, README, and workflow snippets were not applied. Use -ApplyDocs to apply them.' }
