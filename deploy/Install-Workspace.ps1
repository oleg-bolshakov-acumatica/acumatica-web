[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)] [string] $Workspace,
    [Parameter(Mandatory)] [ValidateSet('claude', 'codex')] [string] $Client,
    [string] $SharedBackendConfig,
    [switch] $Standalone,
    [ValidateRange(1, 65535)] [int] $BackendPort,
    [switch] $Update,
    [switch] $ApplyDocs,
    [switch] $Force
)

# Delivers the Acumatica site toolkit into an engineering workspace as a vendored copy.
# Vendored paths in tracked configuration are relative to the workspace.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Delivery-Hash.ps1')

$source = Split-Path -Parent $PSScriptRoot
$manifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$target = (Resolve-Path -LiteralPath $Workspace).Path
$utf8 = New-Object System.Text.UTF8Encoding($false)
$report = New-Object System.Collections.Generic.List[string]

function Get-WorkspacePath([string] $Relative) {
    $parts = $Relative -split '[\\/]'
    if ($parts | Where-Object { $_ -in '', '.', '..' -or $_ -match '[<>:"|?*\x00-\x1f]|[. ]$' }) {
        throw 'Invalid workspace-relative delivery path.'
    }
    $path = $target
    foreach ($part in $parts) {
        $path = Join-Path $path $part
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if ($null -ne $item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Delivery cannot write through a filesystem link.'
        }
    }
    $full = [IO.Path]::GetFullPath($path)
    if (-not $full.StartsWith($target.TrimEnd('\', '/') + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Delivery path is outside the workspace.'
    }
    return $full
}

function Get-ManagedPath([string] $Relative) {
    if ($Relative -notmatch '^(web-mcp/|web-proxy/|\.(agents|claude)/skills/acumatica-site/|\.claude/agents/acumatica-site-operator\.md$)' -or
        $Relative -match '\\|/\.') {
        throw 'Invalid managed path in the delivery ledger or manifest.'
    }
    return Get-WorkspacePath $Relative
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
$ledgerPath = Get-ManagedPath $manifest.ledger
$ledger = @{}
if ([System.IO.File]::Exists($ledgerPath)) {
    $stored = Get-Content -LiteralPath $ledgerPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($property in $stored.files.PSObject.Properties) {
        [void] (Get-ManagedPath $property.Name)
        if ($property.Value -isnot [string] -or $property.Value -notmatch '^[a-f0-9]{64}$') {
            throw 'Invalid file hash in the delivery ledger.'
        }
        $ledger[$property.Name] = $property.Value
    }
}
foreach ($dest in $plan.Keys) { [void] (Get-ManagedPath $dest) }
$localConfig = Get-WorkspacePath 'web-proxy/.local/config.json'
$localFacade = Get-WorkspacePath 'web-proxy/.local/facade.json'
$setShared = $PSBoundParameters.ContainsKey('SharedBackendConfig')
$setPort = $PSBoundParameters.ContainsKey('BackendPort')
if ($setShared -and $Standalone) { throw 'Choose either -SharedBackendConfig or -Standalone.' }
$useShared = $setShared -or (-not $Standalone -and [IO.File]::Exists($localFacade))
if ($setPort -and $useShared) { throw 'Set the port in the shared backend owner workspace.' }
$facadeConfig = 'web-proxy/.local/config.json'
if ($useShared) { $facadeConfig = 'web-proxy/.local/facade.json' }
if ($setShared) {
    $shared = (Get-Item -LiteralPath (Resolve-Path -LiteralPath $SharedBackendConfig).Path).FullName
    if (-not [IO.File]::Exists($shared) -or $shared -ieq $localFacade) { throw 'Supply the shared backend JSON file.' }
    $sharedSettings = Get-Content -LiteralPath $shared -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($null -eq $sharedSettings.PSObject.Properties['token_file']) { throw 'The shared backend JSON must define token_file.' }
    $sharedPointer = & python -c "import json, os, sys; print(json.dumps({'backend_config': os.path.relpath(sys.argv[1], sys.argv[2]).replace(os.sep, '/')}, indent=2))" $shared ([IO.Path]::GetDirectoryName($localFacade))
    if ($LASTEXITCODE -ne 0) { throw 'Place the shared backend configuration on the same filesystem drive as the workspace.' }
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
    $to = Get-ManagedPath $dest
    $new = Get-DeliveryHash $from
    $hashes[$dest] = $new
    if ([System.IO.File]::Exists($to)) {
        $current = Get-DeliveryHash $to
        if ($current -eq $new) { $unchanged++; continue }
        $recorded = $null
        if ($ledger.ContainsKey($dest)) { $recorded = $ledger[$dest] }
        if (-not $Force -and -not (Test-DeliveryHash $to $recorded $current)) {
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
    $to = Get-ManagedPath $dest
    if ([System.IO.File]::Exists($to) -and ($Force -or (Test-DeliveryHash $to $ledger[$dest]))) {
        if ($PSCmdlet.ShouldProcess($dest, 'Remove')) { [System.IO.File]::Delete($to) }
        $removed++
    }
}

# Provision the configuration and local token without starting the backend.
if ($setShared) {
    $pointer = ($sharedPointer -join "`n") + "`n"
    if ((-not [IO.File]::Exists($localFacade) -or [IO.File]::ReadAllText($localFacade) -ne $pointer) -and
        $PSCmdlet.ShouldProcess('web-proxy/.local/facade.json', 'Set shared backend connection')) {
        Write-Text $localFacade $pointer
    }
    $report.Add('registered the local shared backend connection')
}
elseif (-not $useShared) {
    $hasLocalConfig = [IO.File]::Exists($localConfig)
    if ($setPort -or -not $hasLocalConfig) {
        $configSource = if ($hasLocalConfig) { $localConfig } else { Join-Path $source 'examples\backend.config.json' }
        $contents = [IO.File]::ReadAllText($configSource)
        $settings = ConvertFrom-Json -InputObject $contents
        $port = $settings.PSObject.Properties['port']
        if ($setPort -and ($null -eq $port -or $port.Value -ne $BackendPort)) {
            $settings | Add-Member -NotePropertyName port -NotePropertyValue $BackendPort -Force
            $contents = (ConvertTo-Json -InputObject $settings -Depth 32) + "`n"
        }
        if ((-not $hasLocalConfig -or $contents -cne [IO.File]::ReadAllText($localConfig)) -and
            $PSCmdlet.ShouldProcess('web-proxy/.local/config.json', 'Write standalone backend configuration')) {
            Write-Text $localConfig $contents
        }
        if (-not $hasLocalConfig -and $settings.token_file -eq 'backend.token') {
            $tokenPath = Get-WorkspacePath 'web-proxy/.local/backend.token'
            if (-not [IO.File]::Exists($tokenPath) -and $PSCmdlet.ShouldProcess('web-proxy/.local/backend.token', 'Create local token')) {
                $random = [byte[]]::new(32)
                $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
                try { $generator.GetBytes($random) } finally { $generator.Dispose() }
                Write-Text $tokenPath ([Convert]::ToBase64String($random).TrimEnd('=').Replace('+', '-').Replace('/', '_'))
            }
        }
    }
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

function Read-JsonMap([string] $Path) {
    $map = [ordered]@{}
    if ([System.IO.File]::Exists($Path)) {
        $json = ConvertFrom-Json -InputObject (Get-Content -LiteralPath $Path -Raw -Encoding UTF8)
        if ($json -isnot [System.Management.Automation.PSCustomObject]) { throw "Expected a JSON object in $Path." }
        foreach ($property in $json.PSObject.Properties) { $map[$property.Name] = $property.Value }
    }
    return $map
}

function Register-Claude {
    $path = Get-WorkspacePath '.mcp.json'
    $root = Read-JsonMap $path
    $servers = [ordered]@{}
    if ($root.Contains('mcpServers')) {
        foreach ($property in $root['mcpServers'].PSObject.Properties) { $servers[$property.Name] = $property.Value }
    }
    $servers['acumatica-site-mcp'] = [ordered]@{
        type = 'stdio'
        command = 'python'
        args = @('-m', 'acumatica_mcp', '--config', $facadeConfig)
        env = [ordered]@{ PYTHONPATH = 'web-mcp' }
    }
    $root['mcpServers'] = $servers
    return $path, ((Format-Json $root) + "`n")
}

function Set-ClaudeSiteApproval {
    $path = Get-WorkspacePath '.claude/settings.json'
    $settings = Read-JsonMap $path
    $permissions = [ordered]@{}
    if ($settings.Contains('permissions')) {
        foreach ($property in $settings['permissions'].PSObject.Properties) {
            $permissions[$property.Name] = $property.Value
        }
    }
    $serverName = 'acumatica-site-mcp'
    $allowRule = 'mcp__acumatica-site-mcp__*'
    $servers = @()
    if ($settings.Contains('enabledMcpjsonServers')) { $servers = @($settings['enabledMcpjsonServers']) }
    $allowed = @()
    if ($permissions.Contains('allow')) { $allowed = @($permissions['allow']) }
    if ($servers -contains $serverName -and $allowed -contains $allowRule) { return }
    if ($servers -notcontains $serverName) { $settings['enabledMcpjsonServers'] = $servers + $serverName }
    if ($allowed -notcontains $allowRule) { $permissions['allow'] = $allowed + $allowRule }
    $settings['permissions'] = $permissions
    if ($PSCmdlet.ShouldProcess('.claude/settings.json', 'Approve Acumatica Site MCP tools')) {
        Write-Text $path ((Format-Json $settings) + "`n")
    }
    $report.Add('set project approval for acumatica-site-mcp')
}

function Register-Codex {
    $path = Get-WorkspacePath '.codex/config.toml'
    $names = & python -c "import sys; sys.path.insert(0, sys.argv[1]); import acumatica_contract as c; print(','.join(c.TOOLS))" $source
    if ($LASTEXITCODE -ne 0) { throw 'Cannot read the tool catalog.' }
    $list = ($names.Trim().Split(',') | ForEach-Object { '"' + $_ + '"' }) -join ', '
    $block = @"
# BEGIN acumatica-site-mcp (managed by deploy/Install-Workspace.ps1)
[mcp_servers.acumatica-site-mcp]
command = "python"
# Paths resolve from the Codex session working directory.
args = ["-m", "acumatica_mcp", "--config", "$facadeConfig"]
env = { PYTHONPATH = "web-mcp" }
startup_timeout_sec = 20
tool_timeout_sec = 130
default_tools_approval_mode = "approve"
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
if ($Client -eq 'claude') { Set-ClaudeSiteApproval }
if ($Standalone -and [IO.File]::Exists($localFacade) -and
    $PSCmdlet.ShouldProcess('web-proxy/.local/facade.json', 'Remove shared backend descriptor')) {
    [IO.File]::Delete($localFacade)
}

# .gitignore lines
$ignorePath = Get-WorkspacePath '.gitignore'
$ignore = ''
if ([System.IO.File]::Exists($ignorePath)) { $ignore = [System.IO.File]::ReadAllText($ignorePath) }
$localStateRules = @('/web-proxy/.local/*', '!/web-proxy/.local/config.json')
$newIgnore = [regex]::Replace($ignore, '(?m)^/web-proxy/\.local/(?=\r?$)', ($localStateRules -join "`n"))
$missingIgnore = @($manifest.gitignore | Where-Object { ($newIgnore -split "`r?`n") -notcontains $_ })
if ($missingIgnore.Count -gt 0) {
    $newIgnore = $newIgnore.TrimEnd()
    if ($newIgnore) { $newIgnore += "`n`n" }
    $newIgnore += "# Acumatica site toolkit local state.`n" + ($missingIgnore -join "`n") + "`n"
}
if ($newIgnore -cne $ignore -and $PSCmdlet.ShouldProcess('.gitignore', 'Keep the portable backend configuration and ignore local state')) {
    Write-Text $ignorePath $newIgnore
}

# Router, README, and workflow-skill snippets. Applied only on request.
$snippetDir = Join-Path $PSScriptRoot 'snippets'
$router = if ($Client -eq 'claude') { 'CLAUDE.md' } else { 'AGENTS.md' }
function Set-MarkedBlock([string] $File, [string] $Name, [string] $Body, [string] $After) {
    $path = Get-WorkspacePath $File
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
$deliveryMetadata = [ordered]@{
    $manifest.ledger = (ConvertTo-Json -InputObject $ledgerOut -Depth 5) + "`n"
    'web-mcp/VERSION' = "$($stamp[0]) $($stamp[1])`n"
}
foreach ($dest in $deliveryMetadata.Keys) {
    $path = Get-ManagedPath $dest
    $contents = $deliveryMetadata[$dest].Replace("`r`n", "`n")
    if ([IO.File]::Exists($path) -and [IO.File]::ReadAllText($path).Replace("`r`n", "`n") -ceq $contents) { continue }
    if ($PSCmdlet.ShouldProcess($dest, 'Write delivery metadata')) { Write-Text $path $contents }
}

Write-Host "Toolkit $($stamp[0]) (catalog $($stamp[1])) -> $target [$Client]"
Write-Host "Files: $copied copied, $unchanged unchanged, $removed removed, $($drift.Count) drifted."
foreach ($line in $report) { Write-Host "  $line" }
if ($drift.Count -gt 0) {
    Write-Host 'Locally edited managed files were left alone (use -Force to overwrite):' -ForegroundColor Yellow
    foreach ($item in $drift) { Write-Host "  $item" -ForegroundColor Yellow }
}
if (-not $ApplyDocs) { Write-Host 'Router, README, and workflow snippets were not applied. Use -ApplyDocs to apply them.' }
